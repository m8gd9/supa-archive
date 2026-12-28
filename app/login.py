"""Interactive, owner-only Telethon sign-in from the server terminal."""
import asyncio
import getpass
import os
import re
import sys
from telethon import TelegramClient
from .settings import API_ID, API_HASH, OWNER_ID, PROXY_URL, SESSION_FILE


def phone():
    value = getpass.getpass("Номер Telegram с + и кодом страны: ").strip()
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", value):
        raise ValueError("Invalid phone")
    return value


async def login():
    os.umask(0o077)
    client = TelegramClient(str(SESSION_FILE), API_ID, API_HASH, proxy=PROXY_URL or None)
    try:
        await client.connect()
        existing = await client.is_user_authorized()
        if not existing:
            await client.start(phone=phone, code_callback=lambda: getpass.getpass("Код Telegram: ").strip(),
                               password=lambda: getpass.getpass("Пароль 2FA: "))
        me = await client.get_me()
        if not me or me.bot or me.id != OWNER_ID:
            if not existing:
                await client.log_out()
            raise SystemExit("Аккаунт не совпадает с владельцем архива.")
        print("Вход подтверждён.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    if not sys.stdin.isatty():
        raise SystemExit("Нужен интерактивный терминал.")
    try:
        asyncio.run(login())
    except Exception as exc:
        raise SystemExit(f"Ошибка входа: {type(exc).__name__}") from None
