import asyncio
import io
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
from aiogram import Bot
from aiogram.types import BufferedInputFile, FSInputFile

from watcher.quiet import is_quiet

log = logging.getLogger("watcher.alert")

SIREN = Path(__file__).parent / "siren.mp3"
TZ = timezone(timedelta(hours=float(os.getenv("TZ_OFFSET_HOURS", "5"))))  # Ташкент UTC+5


def _tts_mp3(text: str) -> bytes:
    from gtts import gTTS  # pip install gTTS
    buf = io.BytesIO()
    gTTS(text=text, lang="ru").write_to_fp(buf)
    return buf.getvalue()


async def push(text: str, title: str = "WATCHER AI", priority: int = 5) -> bool:
    """Пуш на телефон через ntfy (приложение ntfy). Приоритет 5 пробивает беззвучный режим.
    Тема берётся из NTFY_TOPIC в .env: это как пароль, держи её в секрете."""
    topic = os.getenv("NTFY_TOPIC")
    if not topic:
        log.warning("NTFY_TOPIC не задан в .env, пуш пропущен")
        return False
    payload = {"topic": topic, "title": title, "message": text, "priority": priority, "tags": ["rotating_light"]}
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post("https://ntfy.sh", json=payload, timeout=aiohttp.ClientTimeout(total=15)) as r:
                return r.status == 200
    except Exception:
        log.exception("ntfy error")
        return False


async def alert(bot: Bot, chat_id: int, text: str) -> None:
    """Громкая тревога: пуш ntfy + сирена + одно сообщение 🚨 + голосовое.
    В тихом режиме приходит только одно беззвучное сообщение."""
    now = datetime.now(TZ).strftime("%H:%M:%S")

    if is_quiet():
        try:
            await bot.send_message(chat_id, f"🚨 (тихий режим) {text}\n🕐 {now}", disable_notification=True)
        except Exception:
            log.exception("quiet alert error")
        return

    # 0) пуш на телефон
    asyncio.create_task(push(text))

    # 1) сирена
    if SIREN.exists():
        try:
            await bot.send_voice(chat_id, FSInputFile(SIREN))
        except Exception:
            log.exception("siren error")

    # 2) сообщение: что случилось и когда
    try:
        await bot.send_message(chat_id, f"🚨 ТРЕВОГА: {text}\n🕐 {now}")
    except Exception:
        log.exception("alert message error")

    # 3) голосовое с озвучкой текста
    try:
        mp3 = await asyncio.to_thread(_tts_mp3, text)
        await bot.send_voice(chat_id, BufferedInputFile(mp3, filename="alert.mp3"))
    except Exception:
        log.exception("alert voice error")


async def notify(bot: Bot, chat_id: int, text: str) -> bool:
    """Критичная тревога (в тихом режиме придёт только беззвучное сообщение)."""
    await alert(bot, chat_id, text)
    return True
