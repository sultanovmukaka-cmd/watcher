import asyncio
import logging
import os
import re
from urllib.parse import quote

import aiohttp

log = logging.getLogger("watcher.call")


def _clean(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", html)
    text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()


async def call_me(text: str, repeat: int = 2, attempts: int = 3, pause: int = 45) -> tuple[bool, str]:
    """Звонок в Telegram через CallMeBot. Повторяет при FLOOD/ошибках. Возвращает (успех, пояснение)."""
    user = os.getenv("CALL_USERNAME")
    if not user:
        return False, "CALL_USERNAME не задан в .env"
    url = (
        "http://api.callmebot.com/start.php"
        f"?user={quote(user)}&text={quote(text[:250])}"
        f"&lang=ru-RU-Standard-A&rpt={repeat}&cc=missed"
    )
    last = ""
    for i in range(1, attempts + 1):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=90)) as resp:
                    last = _clean(await resp.text())
        except Exception as exc:
            last = f"Ошибка сети: {str(exc)[:150]}"
        log.info("call attempt %s: %s", i, last[-300:])
        if "Starting Telegram Audio Call" in last and "Error" not in last:
            return True, f"Звонок отправлен (попытка {i})"
        if i < attempts:
            await asyncio.sleep(pause)
    tail = last[-200:]
    if "FLOOD" in last:
        tail = "FLOOD: линии сервиса перегружены, звонок пропущен. Попробуй позже."
    return False, tail