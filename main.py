
import asyncio
import logging
import os
import threading
from collections import defaultdict, deque
from pathlib import Path

from flask import Flask, jsonify
from pyrogram import Client, filters
from pyrogram.types import Message
from pytgcalls import PyTgCalls, filters as call_filters
from pytgcalls.types import MediaStream, StreamEnded
import yt_dlp


# ---------------- LOGGING ----------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

log = logging.getLogger("oxygen-music")


# ---------------- ENVIRONMENT ----------------

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
SESSION_STRING = os.environ["SESSION_STRING"]


# ---------------- DOWNLOAD DIRECTORY ----------------

DOWNLOAD_DIR = Path("/tmp/oxygen_music")
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


# ---------------- TELEGRAM CLIENTS ----------------

bot = Client(
    "oxygen_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
)

user = Client(
    "oxygen_user",
    api_id=API_ID,
    api_hash=API_HASH,
    session_string=SESSION_STRING,
)

calls = PyTgCalls(user)


# ---------------- MUSIC QUEUE ----------------

queues = defaultdict(deque)
now_playing = {}
locks = defaultdict(asyncio.Lock)


# ---------------- FLASK HEALTH SERVER ----------------

web = Flask(__name__)


@web.get("/")
@web.get("/health")
def health():
    return jsonify({
        "ok": True,
        "service": "Oxygen VC Music Bot"
    }), 200


def run_health_server():
    port = int(os.environ.get("PORT", "10000"))

    web.run(
        host="0.0.0.0",
        port=port,
        use_reloader=False
    )


# ---------------- SONG SEARCH ----------------

def search_and_download(query: str):

    options = {
        "format": "bestaudio/best",
        "outtmpl": str(DOWNLOAD_DIR / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": True,
        "cachedir": False,
    }

    with yt_dlp.YoutubeDL(options) as ydl:

        data = ydl.extract_info(
            f"ytsearch1:{query}",
            download=True
        )

        entries = data.get("entries") or []

        if not entries:
            raise ValueError("No song found.")

        item = entries[0]

        path = Path(ydl.prepare_filename(item))

        if not path.exists():

            matches = list(
                DOWNLOAD_DIR.glob(
                    f"{item.get('id', '')}.*"
                )
            )

            if not matches:
                raise FileNotFoundError(
                    "Downloaded audio file not found."
                )

            path = matches[0]

        return {
            "title": item.get("title") or query,
            "path": str(path),
            "webpage_url": item.get("webpage_url", ""),
            "duration": item.get("duration"),
        }


async def get_track(query: str):
    return await asyncio.to_thread(
        search_and_download,
        query
    )


# ---------------- PLAY MUSIC ----------------

async def start_track(chat_id: int, track: dict):

    await calls.play(
        chat_id,
        MediaStream(
            track["path"],
            video_flags=MediaStream.Flags.IGNORE,
        )
    )

    now_playing[chat_id] = track

    log.info(
        "NOW PLAYING | %s | Chat: %s",
        track["title"],
        chat_id
    )


# ---------------- NEXT SONG ----------------

async def play_next(chat_id: int):

    async with locks[chat_id]:

        if not queues[chat_id]:

            now_playing.pop(chat_id, None)

            try:
                await calls.leave_call(chat_id)
            except Exception:
                pass

            log.info("Queue finished | Chat: %s", chat_id)
            return

        track = queues[chat_id].popleft()

        await start_track(chat_id, track)


# ---------------- STREAM END EVENT ----------------

@calls.on_update(call_filters.stream_end())
async def on_stream_end(
    _: PyTgCalls,
    update: StreamEnded
):

    try:
        await play_next(update.chat_id)

    except Exception:
        log.exception(
            "Could not play next song | Chat: %s",
            update.chat_id
        )


# ---------------- START COMMAND ----------------

@bot.on_message(
    filters.command("start") & filters.group
)
async def start_command(
    _: Client,
    message: Message
):

    await message.reply_text(
        "🎧 **Oxygen VC Music Bot**\n\n"
        "Start a Telegram Voice Chat first.\n"
        "Then use /play song name\n\n"
        "Commands:\n"
        "/play - Play music\n"
        "/pause - Pause music\n"
        "/resume - Resume music\n"
        "/skip - Skip song\n"
        "/stop - Stop music\n"
        "/queue - Show queue\n"
        "/volume - Change volume\n"
        "/help - Help"
    )


# ---------------- HELP COMMAND ----------------

@bot.on_message(
    filters.command("help") & filters.group
)
async def help_command(
    _: Client,
    message: Message
):

    await message.reply_text(
        "**🎧 OXYGEN MUSIC BOT**\n\n"
        "/play song name\n"
        "/pause\n"
        "/resume\n"
        "/skip\n"
        "/stop\n"
        "/queue\n"
        "/volume 100\n\n"
        "Hindi, English and Bhojpuri songs can be searched.\n"
        "Voice Chat must already be active."
    )


# ---------------- PLAY COMMAND ----------------

@bot.on_message(
    filters.command("play") & filters.group
)
async def play_command(
    _: Client,
    message: Message
):

    chat_id = message.chat.id

    log.info(
        "PLAY COMMAND RECEIVED | Chat: %s",
        chat_id
    )

    if not message.text:
        return

    parts = message.text.split(maxsplit=1)

    if len(parts) < 2 or not parts[1].strip():

        await message.reply_text(
            "❌ Song name missing.\n\n"
            "Example:\n"
            "/play tune mere jaana"
        )
        return

    query = parts[1].strip()

    status = await message.reply_text(
        f"🔎 Searching song: **{query}**"
    )

    try:

        track = await get_track(query)

        async with locks[chat_id]:

            if chat_id in now_playing:

                queues[chat_id].append(track)

                position = len(queues[chat_id])

                await status.edit_text(
                    f"➕ Added to queue!\n\n"
                    f"🎵 **{track['title']}**\n"
                    f"Position: {position}"
                )

            else:

                await start_track(
                    chat_id,
                    track
                )

                await status.edit_text(
                    f"▶️ **Now Playing**\n\n"
                    f"🎵 {track['title']}"
                )

    except Exception as exc:

        log.exception("PLAY COMMAND FAILED")

        await status.edit_text(
            "❌ Song could not be played.\n\n"
            f"Error: `{type(exc).__name__}: {str(exc)[:250]}`"
        )


# ---------------- PAUSE COMMAND ----------------

@bot.on_message(
    filters.command("pause") & filters.group
)
async def pause_command(
    _: Client,
    message: Message
):

    try:

        await calls.pause(message.chat.id)

        await message.reply_text(
            "⏸ Music paused."
        )

    except Exception as exc:

        log.exception("Pause failed")

        await message.reply_text(
            f"❌ Could not pause: `{type(exc).__name__}`"
        )


# ---------------- RESUME COMMAND ----------------

@bot.on_message(
    filters.command("resume") & filters.group
)
async def resume_command(
    _: Client,
    message: Message
):

    try:

        await calls.resume(message.chat.id)

        await message.reply_text(
            "▶️ Music resumed."
        )

    except Exception as exc:

        log.exception("Resume failed")

        await message.reply_text(
            f"❌ Could not resume: `{type(exc).__name__}`"
        )


# ---------------- SKIP COMMAND ----------------

@bot.on_message(
    filters.command("skip") & filters.group
)
async def skip_command(
    _: Client,
    message: Message
):

    try:

        await play_next(message.chat.id)

        current = now_playing.get(
            message.chat.id
        )

        if current:

            await message.reply_text(
                f"⏭ Now Playing:\n"
                f"🎵 **{current['title']}**"
            )

        else:

            await message.reply_text(
                "⏹ Queue finished."
            )

    except Exception as exc:

        log.exception("Skip failed")

        await message.reply_text(
            f"❌ Skip failed: `{type(exc).__name__}`"
        )


# ---------------- STOP COMMAND ----------------

@bot.on_message(
    filters.command("stop") & filters.group
)
async def stop_command(
    _: Client,
    message: Message
):

    chat_id = message.chat.id

    async with locks[chat_id]:

        queues[chat_id].clear()
        now_playing.pop(chat_id, None)

        try:

            await calls.leave_call(chat_id)

            await message.reply_text(
                "⏹ Music stopped.\nQueue cleared."
            )

        except Exception as exc:

            log.exception("Stop failed")

            await message.reply_text(
                f"Stop result: `{type(exc).__name__}`"
            )


# ---------------- QUEUE COMMAND ----------------

@bot.on_message(
    filters.command("queue") & filters.group
)
async def queue_command(
    _: Client,
    message: Message
):

    chat_id = message.chat.id

    current = now_playing.get(chat_id)
    pending = list(queues[chat_id])

    lines = ["🎧 **OXYGEN MUSIC QUEUE**"]

    if current:

        lines.append(
            f"\n▶️ Now Playing:\n{current['title']}"
        )

    else:

        lines.append(
            "\nNothing is playing."
        )

    if pending:

        lines.append("\n📃 Upcoming Songs:")

        for index, track in enumerate(
            pending,
            start=1
        ):

            lines.append(
                f"{index}. {track['title']}"
            )

    else:

        lines.append(
            "\nQueue is empty."
        )

    await message.reply_text(
        "\n".join(lines)
    )


# ---------------- VOLUME COMMAND ----------------

@bot.on_message(
    filters.command("volume") & filters.group
)
async def volume_command(
    _: Client,
    message: Message
):

    if len(message.command) < 2:

        await message.reply_text(
            "🔊 Use: /volume 100\n"
            "Range: 1-200"
        )
        return

    try:

        volume = int(message.command[1])

        if not 1 <= volume <= 200:
            raise ValueError

        await calls.change_volume_call(
            message.chat.id,
            volume
        )

        await message.reply_text(
            f"🔊 Volume set to {volume}."
        )

    except ValueError:

        await message.reply_text(
            "❌ Volume must be between 1 and 200."
        )

    except Exception as exc:

        log.exception("Volume failed")

        await message.reply_text(
            f"❌ Volume error: `{type(exc).__name__}`"
        )


# ---------------- COMMAND DEBUG LOGGER ----------------

@bot.on_message(
    filters.group & filters.text,
    group=1
)
async def debug_group_commands(
    _: Client,
    message: Message
):

    if message.text.startswith("/"):

        log.info(
            "GROUP COMMAND SEEN | Chat: %s | Text: %s",
            message.chat.id,
            message.text.split()[0]
        )


# ---------------- MAIN ----------------

async def main():

    threading.Thread(
        target=run_health_server,
        daemon=True
    ).start()

    await user.start()

    log.info(
        "Player account connected: %s",
        (await user.get_me()).id
    )

    await bot.start()

    log.info(
        "Bot connected: %s",
        (await bot.get_me()).username
    )

    await calls.start()

    log.info(
        "Oxygen VC Music Bot is running."
    )

    await asyncio.Event().wait()


if __name__ == "__main__":

    try:

        asyncio.run(main())

    except KeyboardInterrupt:

        log.info("Shutdown requested.")
