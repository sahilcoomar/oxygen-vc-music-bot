import asyncio
import logging
import os
import shutil
import threading
from pathlib import Path
from collections import defaultdict, deque

import yt_dlp
from flask import Flask, jsonify
from pyrogram import Client, filters
from pyrogram.types import Message
from pytgcalls import PyTgCalls, filters as call_filters
from pytgcalls.types import MediaStream, StreamEnded


# =============== LOGGING ===============

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)

log = logging.getLogger("oxygen-music")


# =============== ENVIRONMENT ===============

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
SESSION_STRING = os.environ["SESSION_STRING"]


# =============== DOWNLOAD & COOKIES DIRECTORY ===============

DOWNLOAD_DIR = Path("/tmp/oxygen_music")
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
RUNTIME_COOKIE_FILE = DOWNLOAD_DIR / "cookies.txt"


def prepare_cookies():
    secret_paths = [
        Path("/etc/secrets/cookies.txt"),
        Path("cookies.txt"),
    ]

    for src in secret_paths:
        if src.exists() and src.stat().st_size > 0:
            shutil.copyfile(src, RUNTIME_COOKIE_FILE)
            return str(RUNTIME_COOKIE_FILE)

    cookies_env = os.environ.get("COOKIES_CONTENT", "").strip()
    if cookies_env:
        RUNTIME_COOKIE_FILE.write_text(cookies_env, encoding="utf-8")
        return str(RUNTIME_COOKIE_FILE)

    return None


# =============== TELEGRAM CLIENTS ===============

bot = Client(
    "oxygen_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN
)

user = Client(
    "oxygen_user",
    api_id=API_ID,
    api_hash=API_HASH,
    session_string=SESSION_STRING
)

calls = PyTgCalls(user)


# =============== MUSIC QUEUE ===============

queues = defaultdict(deque)
now_playing = {}
locks = defaultdict(asyncio.Lock)


# =============== HEALTH SERVER ===============

web = Flask(__name__)


@web.get("/")
@web.get("/health")
def health():
    return jsonify({
        "ok": True,
        "service": "Oxygen VC Music Bot"
    }), 200


def run_health_server():
    web.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "10000")),
        use_reloader=False
    )


# =============== DOWNLOAD HELPERS ===============

def download_from_source(query, source):

    if source == "youtube":
        search_query = "ytsearch1:" + query
    else:
        search_query = "scsearch1:" + query

    options = {
        "format": "bestaudio/best",
        "outtmpl": str(DOWNLOAD_DIR / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "cachedir": False,
        "socket_timeout": 25,
        "retries": 2,
        "fragment_retries": 2,
    }

    if source == "youtube":
        options["extractor_args"] = {
            "youtube": {
                "player_client": ["tv_embedded", "android_vr", "web"]
            }
        }
        cookie_path = prepare_cookies()
        if cookie_path:
            options["cookiefile"] = cookie_path

    with yt_dlp.YoutubeDL(options) as ydl:

        result = ydl.extract_info(
            search_query,
            download=True
        )

        entries = result.get("entries") or []

        if not entries:
            raise ValueError("No matching song found.")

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
            "url": item.get("webpage_url", ""),
            "source": source,
            "duration": item.get("duration")
        }


def search_and_download(query):

    errors = []

    # SoundCloud first (works without cookies), YouTube as fallback
    sources = ["soundcloud", "youtube"]

    for source in sources:

        try:

            log.info(
                "Searching %s for: %s",
                source,
                query
            )

            track = download_from_source(
                query,
                source
            )

            log.info(
                "Downloaded from %s: %s",
                source,
                track["title"]
            )

            return track

        except Exception as exc:

            log.exception(
                "%s download failed",
                source
            )

            errors.append(
                f"{source}: {type(exc).__name__}: {str(exc)[:180]}"
            )

    raise RuntimeError(
        "All music sources failed: " + " | ".join(errors)
    )


async def get_track(query):
    return await asyncio.to_thread(
        search_and_download,
        query
    )


# =============== PLAY TRACK ===============

async def start_track(chat_id, track):

    await calls.play(
        chat_id,
        MediaStream(
            track["path"],
            video_flags=MediaStream.Flags.IGNORE
        )
    )

    now_playing[chat_id] = track

    log.info(
        "NOW PLAYING: %s | SOURCE: %s | CHAT: %s",
        track["title"],
        track["source"],
        chat_id
    )


# =============== NEXT TRACK ===============

async def play_next(chat_id):

    async with locks[chat_id]:

        if not queues[chat_id]:

            now_playing.pop(chat_id, None)

            try:
                await calls.leave_call(chat_id)
            except Exception:
                log.info("No active call to leave.")

            return None

        track = queues[chat_id].popleft()

        await start_track(
            chat_id,
            track
        )

        return track


# =============== STREAM END EVENT ===============

@calls.on_update(call_filters.stream_end())
async def on_stream_end(_, update: StreamEnded):

    try:

        await play_next(update.chat_id)

    except Exception:

        log.exception(
            "Next track playback failed: %s",
            update.chat_id
        )


# =============== START COMMAND ===============

@bot.on_message(filters.command("start"))
async def start_command(_, message: Message):

    await message.reply_text(
        "🎧 **OXYGEN VC MUSIC BOT**\n\n"
        "Welcome!\n\n"
        "Start a Telegram Voice Chat and use:\n"
        "/play song name\n\n"
        "Type /help for all commands."
    )


# =============== HELP COMMAND ===============

@bot.on_message(filters.command("help"))
async def help_command(_, message: Message):

    await message.reply_text(
        "🎵 **OXYGEN MUSIC COMMANDS**\n\n"
        "/play song name - Play music\n"
        "/pause - Pause music\n"
        "/resume - Resume music\n"
        "/skip - Skip current song\n"
        "/stop - Stop music\n"
        "/queue - Show queue\n"
        "/volume 100 - Set volume\n\n"
        "Hindi, English and Bhojpuri search supported.\n"
        "Voice Chat must already be active."
    )


# =============== PLAY COMMAND ===============

@bot.on_message(
    filters.command("play") & filters.group
)
async def play_command(_, message: Message):

    chat_id = message.chat.id

    log.info(
        "PLAY COMMAND RECEIVED: %s",
        message.text
    )

    parts = message.command or []

    if len(parts) < 2:

        await message.reply_text(
            "❌ Song name missing!\n\n"
            "Example:\n"
            "/play tune mere jaana"
        )
        return

    query = " ".join(parts[1:]).strip()

    status = await message.reply_text(
        f"🔎 Searching: **{query}**"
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
                    f"Position: {position}\n"
                    f"Source: {track['source']}"
                )

            else:

                await start_track(
                    chat_id,
                    track
                )

                await status.edit_text(
                    f"▶️ **NOW PLAYING**\n\n"
                    f"🎵 {track['title']}\n"
                    f"Source: {track['source']}"
                )

    except Exception as exc:

        log.exception("PLAY COMMAND FAILED")

        await status.edit_text(
            "❌ Song could not be played.\n\n"
            f"`{type(exc).__name__}: {str(exc)[:300]}`"
        )


# =============== PAUSE COMMAND ===============

@bot.on_message(
    filters.command("pause") & filters.group
)
async def pause_command(_, message: Message):

    try:

        await calls.pause(message.chat.id)

        await message.reply_text(
            "⏸ Music paused."
        )

    except Exception as exc:

        log.exception("Pause failed")

        await message.reply_text(
            f"❌ Pause failed: `{type(exc).__name__}`"
        )


# =============== RESUME COMMAND ===============

@bot.on_message(
    filters.command("resume") & filters.group
)
async def resume_command(_, message: Message):

    try:

        await calls.resume(message.chat.id)

        await message.reply_text(
            "▶️ Music resumed."
        )

    except Exception as exc:

        log.exception("Resume failed")

        await message.reply_text(
            f"❌ Resume failed: `{type(exc).__name__}`"
        )


# =============== SKIP COMMAND ===============

@bot.on_message(
    filters.command("skip") & filters.group
)
async def skip_command(_, message: Message):

    try:

        track = await play_next(
            message.chat.id
        )

        if track:

            await message.reply_text(
                f"⏭ Now Playing:\n🎵 **{track['title']}**"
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


# =============== STOP COMMAND ===============

@bot.on_message(
    filters.command("stop") & filters.group
)
async def stop_command(_, message: Message):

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
                f"Stop error: `{type(exc).__name__}`"
            )


# =============== QUEUE COMMAND ===============

@bot.on_message(
    filters.command("queue") & filters.group
)
async def queue_command(_, message: Message):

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


# =============== VOLUME COMMAND ===============

@bot.on_message(
    filters.command("volume") & filters.group
)
async def volume_command(_, message: Message):

    parts = message.command or []

    if len(parts) < 2:

        await message.reply_text(
            "🔊 Use: /volume 100\nRange: 1-200"
        )
        return

    try:

        volume = int(parts[1])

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


# =============== DEBUG LOGGER ===============

@bot.on_message(
    filters.group & filters.text,
    group=1
)
async def debug_group_commands(_, message: Message):

    if message.text and message.text.startswith("/"):

        log.info(
            "GROUP COMMAND RECEIVED: %s",
            message.text[:150]
        )


# =============== MAIN ===============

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
        "Bot connected: @%s",
        (await bot.get_me()).username
    )

    await calls.start()

    log.info(
        "OXYGEN MUSIC BOT IS RUNNING"
    )

    await asyncio.Event().wait()


if __name__ == "__main__":

    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        log.info("Bot shutdown requested.")
