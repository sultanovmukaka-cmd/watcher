import asyncio
import html
import shutil
from datetime import datetime

import aiohttp
import feedparser
import psutil

from watcher.config import settings


def _fmt_secs(secs):
    if secs in (None, psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
        return None
    h, m = divmod(int(secs) // 60, 60)
    return f"{h} ч {m} мин" if h else f"{m} мин"


def battery_text() -> str:
    b = psutil.sensors_battery()
    if b is None:
        return "🔋 Батарея не найдена (возможно, это стационарный ПК)."
    icon = "🔌" if b.power_plugged else "🔋"
    state = "заряжается / подключено к сети" if b.power_plugged else "работает от батареи"
    text = f"{icon} Заряд: {b.percent:.0f}%\nСостояние: {state}"
    left = _fmt_secs(b.secsleft)
    if left and not b.power_plugged:
        text += f"\nОсталось примерно: {left}"
    return text


async def pc_text() -> str:
    cpu = await asyncio.to_thread(psutil.cpu_percent, 1)
    ram = psutil.virtual_memory().percent
    du = shutil.disk_usage("/")
    disk = du.used / du.total * 100
    uptime = datetime.now() - datetime.fromtimestamp(psutil.boot_time())
    hours, rem = divmod(int(uptime.total_seconds()), 3600)
    return (
        "💻 Состояние ПК\n"
        f"CPU: {cpu:.0f}%\n"
        f"RAM: {ram:.0f}%\n"
        f"Диск: занято {disk:.0f}%\n"
        f"Аптайм: {hours} ч {rem // 60} мин\n\n"
        + battery_text()
    )


async def news_text(limit: int = 8) -> str:
    if not settings.rss_urls:
        return "Список RSS-источников пуст. Добавь RSS_URLS в .env."
    per_feed = max(2, limit // len(settings.rss_urls))
    lines = []
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "WATCHER-AI/1.0"}) as session:
        for url in settings.rss_urls:
            try:
                async with session.get(url) as resp:
                    resp.raise_for_status()
                    body = await resp.read()
                feed = feedparser.parse(body)
                for e in feed.entries[:per_feed]:
                    title = html.escape(e.get("title", "Без заголовка").strip())
                    link = html.escape(e.get("link", ""), quote=True)
                    lines.append(f'• <a href="{link}">{title}</a>' if link else f"• {title}")
            except Exception:
                lines.append(f"⚠️ Не удалось загрузить: {html.escape(url)}")
    return "📰 Свежие новости\n\n" + "\n".join(lines[:limit + 2])


async def news_plain(limit: int = 8) -> str:
    """Новости простым текстом (для AI-мозга)."""
    if not settings.rss_urls:
        return "Список RSS-источников пуст."
    per_feed = max(2, limit // len(settings.rss_urls))
    out = []
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "WATCHER-AI/1.0"}) as session:
        for url in settings.rss_urls:
            try:
                async with session.get(url) as resp:
                    resp.raise_for_status()
                    body = await resp.read()
                for e in feedparser.parse(body).entries[:per_feed]:
                    out.append(f"- {e.get('title', '').strip()} | {e.get('link', '')}")
            except Exception:
                out.append(f"(не удалось загрузить {url})")
    return "\n".join(out[:limit + 2])
