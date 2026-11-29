import asyncio
import html
import logging
from datetime import datetime, timedelta
from pathlib import Path

import aiohttp

from watcher.config import settings
from watcher.system import battery_text, news_text

log = logging.getLogger("watcher.summary")

LAT, LON = 41.31, 69.24  # Ташкент
DAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
WEATHER_CODES = {
    0: "ясно", 1: "в основном ясно", 2: "переменная облачность", 3: "пасмурно",
    45: "туман", 48: "туман", 51: "морось", 53: "морось", 55: "морось",
    61: "дождь", 63: "дождь", 65: "сильный дождь", 71: "снег", 73: "снег", 75: "сильный снег",
    80: "ливень", 81: "ливень", 82: "сильный ливень", 95: "гроза", 96: "гроза", 99: "гроза",
}


async def _get_json(url: str):
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "WATCHER-AI/1.0"}) as s:
        async with s.get(url) as r:
            r.raise_for_status()
            return await r.json(content_type=None)


def parse_rates(data) -> str:
    latest = {}
    for item in data:
        ccy = item.get("Ccy")
        if ccy not in ("USD", "EUR", "RUB"):
            continue
        d = datetime.strptime(item["Date"], "%d.%m.%Y")
        if ccy not in latest or d > latest[ccy][0]:
            latest[ccy] = (d, item)
    parts = []
    for ccy in ("USD", "EUR", "RUB"):
        if ccy in latest:
            it = latest[ccy][1]
            diff = float(it.get("Diff", 0) or 0)
            arrow = "▲" if diff > 0 else "▼" if diff < 0 else "•"
            parts.append(f"{ccy} {float(it['Rate']):,.2f} {arrow}{abs(diff):.2f}".replace(",", " "))
    return "💵 Курс ЦБ (сум):\n" + "\n".join(parts) if parts else "💵 Курс ЦБ: нет данных."


def parse_weather(data) -> str:
    cur, day = data["current"], data["daily"]
    desc = WEATHER_CODES.get(cur.get("weather_code"), "")
    return (
        f"🌤 Ташкент: сейчас {cur['temperature_2m']:.0f}°C, {desc}\n"
        f"Днём до {day['temperature_2m_max'][0]:.0f}°C, ночью {day['temperature_2m_min'][0]:.0f}°C, "
        f"осадки до {day['precipitation_probability_max'][0]}%"
    )


async def rates_text() -> str:
    try:
        return parse_rates(await _get_json("https://cbu.uz/ru/arkhiv-kursov-valyut/json/"))
    except Exception as exc:
        log.warning("rates error: %s", exc)
        return "💵 Курс ЦБ: сейчас недоступен."


async def weather_text() -> str:
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
        "&current=temperature_2m,weather_code"
        "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        "&timezone=Asia%2FTashkent&forecast_days=1"
    )
    try:
        return parse_weather(await _get_json(url))
    except Exception as exc:
        log.warning("weather error: %s", exc)
        return "🌤 Погода: сейчас недоступна."


def schedule_text(now: datetime | None = None) -> str | None:
    """schedule.txt: по строке на день, например  пн: 08:30 Математика; 09:30 Физика"""
    path = Path(settings.schedule_file)
    if not path.exists():
        return None
    key = DAYS[(now or datetime.now()).weekday()]
    for line in path.read_text(encoding="utf-8").splitlines():
        if ":" in line and line.split(":", 1)[0].strip().lower() == key:
            items = [i.strip() for i in line.split(":", 1)[1].split(";") if i.strip()]
            if items:
                return "📚 Сегодня:\n" + "\n".join(f"• {i}" for i in items)
    return "📚 Сегодня занятий нет."


async def build_summary() -> str:
    rates, weather, news = await asyncio.gather(rates_text(), weather_text(), news_text(3))
    parts = [f"☀️ Доброе утро! {datetime.now():%d.%m.%Y}", html.escape(weather), html.escape(rates)]
    sched = schedule_text()
    if sched:
        parts.append(html.escape(sched))
    parts.append(html.escape(battery_text()))
    parts.append(news)
    return "\n\n".join(parts)


def _next_run(hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    now = datetime.now()
    run = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return run if run > now else run + timedelta(days=1)


async def summary_loop(bot):
    if not settings.summary_time:
        return
    while True:
        try:
            run = _next_run(settings.summary_time)
            await asyncio.sleep((run - datetime.now()).total_seconds())
            if settings.chat_id:
                await bot.send_message(settings.chat_id, await build_summary(), parse_mode="HTML")
            await asyncio.sleep(60)
        except Exception:
            log.exception("summary loop error")
            await asyncio.sleep(60)
