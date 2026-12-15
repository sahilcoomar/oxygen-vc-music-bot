# Oxygen VC Music Bot

Telegram group voice-chat music bot. A BotFather bot handles commands; a separate Telegram user session joins the group voice chat and streams audio.

## Commands

- `/play song name`
- `/pause`
- `/resume`
- `/skip`
- `/stop`
- `/queue`
- `/volume 1-200`
- `/help`

## Important

- The voice chat must already be running.
- Add both the BotFather bot and the Telegram player account to the group.
- The player account must be allowed to join the voice chat.
- Use this only for audio you have permission to stream.
- Keep `BOT_TOKEN`, `API_HASH`, and especially `SESSION_STRING` secret.
- Render Free web services can sleep after 15 minutes without inbound traffic and can restart; this is for testing, not reliable 24/7 playback.

## Render deployment

1. Push these files to a GitHub repository.
2. In Render, choose **New + → Blueprint** and connect the repository (or create a Docker Web Service).
3. Add environment variables:
   - `API_ID`
   - `API_HASH`
   - `BOT_TOKEN`
   - `SESSION_STRING`
4. Deploy and inspect the logs. The service should report that the player account and bot connected.
5. Open the Render service URL plus `/health`; it should return `{"ok":true,...}`.

## Create a player session

Run `generate_session.py` on your own computer or Android Termux after installing `pyrogram` and `tgcrypto`. Enter your phone number and Telegram login code when prompted. If two-step verification is enabled, enter its password in the local terminal. Put the printed session string in Render's `SESSION_STRING` environment variable only.

## Telegram setup

1. Create a bot with `@BotFather` using `/newbot`.
2. Add the bot and the player Telegram account to your group.
3. Start a group voice chat.
4. Send `/play song name` in the group.

## Notes

- YouTube search/download behavior can change; `yt-dlp` may need updating if the source site changes.
- The bot queues tracks and advances when PyTgCalls reports a stream end.
- The free Render plan is not suitable for continuous production playback.
