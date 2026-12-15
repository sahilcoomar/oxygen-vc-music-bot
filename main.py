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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("oxygen-music")

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
SESSION_STRING = os.environ["SESSION_STRING"]

DOWNLOAD_DIR = Path("/tmp/oxygen_music")
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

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

queues = defaultdict(deque)
now_playing = {}
locks = defaultdict(asyncio.Lock)

web = Flask(__name__)

@web.get("/")
@web.get("/health")
def health():
    return jsonify({"ok": True, "service": "Oxygen VC Music Bot"}), 200

def run_health_server():
    port = int(os.environ.get("PORT", "10000"))
    web.run(host="0.0.0.0", port=port, use_reloader=False)

def search_and_download(query: str):
    options = {
        "format": "bestaudio/best",
        "outtmpl": str(DOWNLOAD_DIR / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        data = ydl.extract_info(f"ytsearch1:{query}", download=True)
        entries = data.get("entries") or []
        if not entries:
            raise ValueError("No matching audio result was found.")
        item = entries[0]
        path = Path(ydl.prepare_filename(item))
        if not path.exists():
            # Some extractors alter the extension after download.
            matches = list(DOWNLOAD_DIR.glob(f"{item.get('id', '')}.*"))
            if not matches:
                raise FileNotFoundError("Downloaded audio file was not found.")
            path = matches[0]
        return {
            "title": item.get("title") or query,
            "path": str(path),
            "webpage_url": item.get("webpage_url", ""),
            "duration": item.get("duration"),
        }

async def get_track(query: str):
    return await asyncio.to_thread(search_and_download, query)

async def start_track(chat_id: int, track: dict):
    await calls.play(
        chat_id,
        MediaStream(
            track["path"],
            video_flags=MediaStream.Flags.IGNORE,
        ),
    )
    now_playing[chat_id] = track

async def play_next(chat_id: int):
    async with locks[chat_id]:
        if not queues[chat_id]:
            now_playing.pop(chat_id, None)
            try:
                await calls.leave_call(chat_id)
            except Exception:
                pass
            return
        track = queues[chat_id].popleft()
        await start_track(chat_id, track)

@calls.on_update(call_filters.stream_end())
async def on_stream_end(_: PyTgCalls, update: StreamEnded):
    try:
        await play_next(update.chat_id)
    except Exception:
        log.exception("Could not start the next queued track in %s", update.chat_id)

def is_group(message: Message):
    return bool(message.chat and message.chat.type in ("group", "supergroup"))

@bot.on_message(filters.command("start"))
async def start_command(_: Client, message: Message):
    await message.reply_text(
        "🎧 **Oxygen VC Music Bot**\n\n"
        "Add this bot and the linked player account to your group, "
        "start a voice chat, then use /play.\n\n"
        "Commands: /play, /pause, /resume, /skip, /stop, /queue, /volume, /help"
    )

@bot.on_message(filters.command("help"))
async def help_command(_: Client, message: Message):
    await message.reply_text(
        "**Oxygen Music Commands**\n"
        "/play song name — search and play audio\n"
        "/pause — pause playback\n"
        "/resume — resume playback\n"
        "/skip — skip current track\n"
        "/stop — stop and clear queue\n"
        "/queue — show queued tracks\n"
        "/volume 1-200 — set volume\n\n"
        "A voice chat must already be active. The player Telegram account "
        "must be a member of this group."
    )

@bot.on_message(filters.command("play") & filters.group)
async def play_command(_: Client, message: Message):
    if not is_group(message):
        return
    if len(message.command) < 2:
        await message.reply_text("Use: `/play song name`")
        return

    query = message.text.split(maxsplit=1)[1].strip()
    status = await message.reply_text(f"🔎 Searching: **{query}**")
    try:
        track = await get_track(query)
        chat_id = message.chat.id
        async with locks[chat_id]:
            if chat_id in now_playing:
                queues[chat_id].append(track)
                position = len(queues[chat_id])
                await status.edit_text(
                    f"➕ Added to queue: **{track['title']}**\nPosition: {position}"
                )
            else:
                await start_track(chat_id, track)
                await status.edit_text(f"▶️ Now playing: **{track['title']}**")
    except Exception as exc:
        log.exception("Play command failed")
        await status.edit_text(
            "❌ Could not play that search. Check the Render logs and try another title.\n"
            f"`{type(exc).__name__}: {str(exc)[:250]}`"
        )

@bot.on_message(filters.command("pause") & filters.group)
async def pause_command(_: Client, message: Message):
    try:
        await calls.pause(message.chat.id)
        await message.reply_text("⏸ Paused.")
    except Exception as exc:
        await message.reply_text(f"Could not pause: `{type(exc).__name__}`")

@bot.on_message(filters.command("resume") & filters.group)
async def resume_command(_: Client, message: Message):
    try:
        await calls.resume(message.chat.id)
        await message.reply_text("▶️ Resumed.")
    except Exception as exc:
        await message.reply_text(f"Could not resume: `{type(exc).__name__}`")

@bot.on_message(filters.command("skip") & filters.group)
async def skip_command(_: Client, message: Message):
    try:
        await play_next(message.chat.id)
        current = now_playing.get(message.chat.id)
        if current:
            await message.reply_text(f"⏭ Now playing: **{current['title']}**")
        else:
            await message.reply_text("⏹ Queue finished; left the voice chat.")
    except Exception as exc:
        log.exception("Skip failed")
        await message.reply_text(f"Could not skip: `{type(exc).__name__}`")

@bot.on_message(filters.command("stop") & filters.group)
async def stop_command(_: Client, message: Message):
    chat_id = message.chat.id
    queues[chat_id].clear()
    now_playing.pop(chat_id, None)
    try:
        await calls.leave_call(chat_id)
        await message.reply_text("⏹ Music stopped and queue cleared.")
    except Exception as exc:
        await message.reply_text(f"Stopped/left call: `{type(exc).__name__}`")

@bot.on_message(filters.command("queue") & filters.group)
async def queue_command(_: Client, message: Message):
    chat_id = message.chat.id
    current = now_playing.get(chat_id)
    pending = list(queues[chat_id])
    lines = ["🎧 **Music Queue**"]
    if current:
        lines.append(f"▶️ Now: {current['title']}")
    else:
        lines.append("Nothing is playing.")
    if pending:
        lines.extend(f"{i}. {track['title']}" for i, track in enumerate(pending, 1))
    else:
        lines.append("Queue is empty.")
    await message.reply_text("\n".join(lines))

@bot.on_message(filters.command("volume") & filters.group)
async def volume_command(_: Client, message: Message):
    if len(message.command) < 2:
        await message.reply_text("Use: `/volume 100` (range 1–200)")
        return
    try:
        volume = int(message.command[1])
        if not 1 <= volume <= 200:
            raise ValueError
        await calls.change_volume_call(message.chat.id, volume)
        await message.reply_text(f"🔊 Volume set to {volume}.")
    except ValueError:
        await message.reply_text("Volume must be a number from 1 to 200.")
    except Exception as exc:
        await message.reply_text(f"Could not change volume: `{type(exc).__name__}`")

async def main():
    threading.Thread(target=run_health_server, daemon=True).start()
    await user.start()
    log.info("Player account connected: %s", (await user.get_me()).id)
    await bot.start()
    log.info("Bot connected: %s", (await bot.get_me()).username)
    await calls.start()
    log.info("Oxygen VC Music Bot is running.")
    await asyncio.Event().wait()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Shutdown requested.")
