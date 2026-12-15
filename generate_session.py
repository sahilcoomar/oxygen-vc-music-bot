"""
Run this script on your own computer/Termux, not on a public website.
Install first: pip install pyrogram tgcrypto
Set API_ID and API_HASH as environment variables, then run:
    python generate_session.py

Keep the printed SESSION_STRING private. Anyone with it can access your
Telegram account. Never paste it into chats or commit it to GitHub.
"""
import asyncio
import os
from pyrogram import Client

async def main():
    api_id = int(os.environ["API_ID"])
    api_hash = os.environ["API_HASH"]
    app = Client(
        "oxygen_session",
        api_id=api_id,
        api_hash=api_hash,
        in_memory=True,
    )
    await app.start()
    print("\nYour SESSION_STRING (keep it secret):\n")
    print(await app.export_session_string())
    await app.stop()

if __name__ == "__main__":
    asyncio.run(main())
