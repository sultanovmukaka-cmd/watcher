"""Связь с ноутбуком (серверная часть).
Агент на ноутбуке каждые ~10 секунд шлёт сюда данные (батарея, нагрузка) и забирает команды.
Запросы подписаны HMAC, сам ключ по сети не передаётся. Фото и скриншоты агент шлёт сразу в Telegram."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiohttp import web

from watcher.alert import notify
from watcher.config import settings
from watcher.quiet import is_quiet
from watcher.state import state

log = logging.getLogger("watcher.remote")

PORT = int(os.getenv("AGENT_PORT", "8787"))
TZ = timezone(timedelta(hours=float(os.getenv("TZ_OFFSET_HOURS", "5"))))
OFFLINE_AFTER = 90      # секунд тишины, после которых ноутбук считается оффлайн
CHECK_EVERY = 15
BATTERY_LOW = 20
BATTERY_CRIT = 8
CPU_LIMIT = 90
RAM_LIMIT = 90
DISK_LIMIT = 95
BAD_CHECKS = 6          # проверок подряд (по ~15 сек), чтобы пожаловаться на CPU/RAM
COOLDOWN = 15 * 60
SHUTDOWN_DELAY = 30
ARM_DELAY = 30

_FILE = Path("remote.json")
_d: dict = {"last_seen": 0.0, "t": {}, "away": False}
_pending: dict = {}      # id -> команда, пока агент не подтвердит выполнение
_next_id = 1
_seen_nonces: dict = {}


# ---------- хранение ----------
def _load() -> None:
    try:
        _d.update(json.loads(_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass


def _save() -> None:
    try:
        _FILE.write_text(json.dumps(_d), encoding="utf-8")
    except Exception:
        log.exception("remote save error")


# ---------- подпись ----------
def _key() -> bytes:
    return os.getenv("AGENT_KEY", "").encode()


def _sign(msg: bytes) -> str:
    return hmac.new(_key(), msg, hashlib.sha256).hexdigest()


def _check(request, body: bytes):
    ts = request.headers.get("X-Ts", "")
    nonce = request.headers.get("X-Nonce", "")
    sig = request.headers.get("X-Sig", "")
    if not _key() or not ts.isdigit() or not nonce or len(nonce) > 64:
        return False, ""
    if abs(time.time() - int(ts)) > 60:
        return False, ""
    if not hmac.compare_digest(_sign(f"{ts}.{nonce}.".encode() + body), sig):
        return False, ""
    now = time.time()
    for n, t in list(_seen_nonces.items()):
        if now - t > 180:
            del _seen_nonces[n]
    if nonce in _seen_nonces:  # повтор перехваченного запроса
        return False, ""
    _seen_nonces[nonce] = now
    return True, nonce


async def _heartbeat(request):
    body = await request.read()
    ok, nonce = _check(request, body)
    if not ok:
        return web.Response(status=403, text="forbidden")
    try:
        data = json.loads(body)
    except Exception:
        return web.Response(status=400, text="bad json")

    _d["last_seen"] = time.time()
    if isinstance(data.get("t"), dict):
        _d["t"] = data["t"]
    for i in data.get("acked", []):
        try:
            _pending.pop(int(i), None)
        except (TypeError, ValueError):
            pass
    _save()

    resp = {
        "commands": [{"id": i, "cmd": c} for i, c in _pending.items()],
        "away": bool(_d.get("away")),
        "quiet": is_quiet(),
    }
    rb = json.dumps(resp).encode()
    ts = str(int(time.time()))
    return web.Response(body=rb, content_type="application/json",
                        headers={"X-Ts": ts, "X-Sig": _sign(f"{ts}.{nonce}.".encode() + rb)})


# ---------- API для main.py ----------
def is_online() -> bool:
    seen = _d.get("last_seen") or 0
    return bool(seen) and time.time() - seen <= OFFLINE_AFTER


def _hhmm(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")


def send_command(cmd: str) -> bool:
    """Ставит команду в очередь для ноутбука. False, если ноутбук оффлайн."""
    global _next_id
    if not is_online():
        return False
    _pending[_next_id] = cmd
    _next_id += 1
    return True


def set_away(value: bool) -> None:
    _d["away"] = bool(value)
    _save()


def offline_text() -> str:
    seen = _d.get("last_seen") or 0
    if not seen:
        return "💻 Ноутбук ещё ни разу не выходил на связь."
    return f"💻 Ноутбук оффлайн, последний сигнал в {_hhmm(seen)}. Команду отправить не получилось."


def _prefix() -> str:
    seen = _d.get("last_seen") or 0
    if not seen:
        return "💻 Ноутбук ещё ни разу не выходил на связь.\n"
    if not is_online():
        return f"⚠️ Ноутбук оффлайн, последний сигнал в {_hhmm(seen)}. Данные ниже старые.\n"
    return ""


def _battery_line() -> str:
    t = _d.get("t", {})
    pct, plugged = t.get("battery"), t.get("plugged")
    if pct is None:
        return "🔋 Батареи нет"
    return f"🔋 Заряд {int(pct)}%, {'на зарядке 🔌' if plugged else 'не на зарядке'}"


def battery_text() -> str:
    if not _d.get("last_seen"):
        return "💻 Ноутбук ещё ни разу не выходил на связь."
    return _prefix() + _battery_line()


def pc_text() -> str:
    if not _d.get("last_seen"):
        return "💻 Ноутбук ещё ни разу не выходил на связь."
    t = _d.get("t", {})
    up = int(t.get("uptime_min", 0))
    return (_prefix() +
            f"💻 CPU {t.get('cpu', 0):.0f}%, RAM {t.get('ram', 0):.0f}%, диск {t.get('disk', 0):.0f}% занят\n"
            f"⏱ Работает {up // 60} ч {up % 60} мин\n{_battery_line()}")


def status_text() -> str:
    seen = _d.get("last_seen") or 0
    if not seen:
        line = "💻 Ноутбук: ещё не выходил на связь"
    elif is_online():
        line = f"💻 Ноутбук: онлайн. {_battery_line()}"
    else:
        line = f"💻 Ноутбук: оффлайн с {_hhmm(seen)}. {_battery_line()}"
    guard = "🔒 Охрана: включена" if _d.get("away") else "🏠 Охрана: выключена"
    return f"{line}\n{guard}"


# ---------- мониторинг по данным агента ----------
async def _say(bot, text: str) -> None:
    if settings.chat_id:
        try:
            await bot.send_message(settings.chat_id, text, disable_notification=True)
        except Exception:
            log.exception("send error")


async def _alarm(bot, text: str) -> None:
    if settings.chat_id:
        try:
            await notify(bot, settings.chat_id, text)
        except Exception:
            log.exception("notify error")


async def _offline_alert(bot) -> None:
    t = _d.get("t", {})
    pct, plugged = t.get("battery"), t.get("plugged")
    when = _hhmm(_d["last_seen"])
    if pct is not None and plugged is False and pct <= 10:
        guess = "Скорее всего, разрядился."
    else:
        guess = "Выключен, спит или пропал интернет."
    info = f"Последний сигнал в {when}" + (f", заряд {int(pct)}%" if pct is not None else "") + "."
    if _d.get("away"):
        await _alarm(bot, f"Ноутбук пропал со связи в режиме Ушёл. {info}")
    else:
        await _say(bot, f"💻 Ноутбук пропал со связи. {info} {guess}")


async def _monitor(bot) -> None:
    online = None
    offline_since = 0.0
    was_plugged = None
    low_sent = crit_sent = False
    bad = {"cpu": 0, "ram": 0}
    last_sent = {"cpu": 0.0, "ram": 0.0, "disk": 0.0}
    while True:
        await asyncio.sleep(CHECK_EVERY)
        try:
            seen = _d.get("last_seen") or 0
            if not seen:
                continue
            now_online = time.time() - seen <= OFFLINE_AFTER
            if online is None:  # первый цикл после запуска сервера: просто запоминаем состояние
                online = now_online
                offline_since = seen
                was_plugged = _d["t"].get("plugged")
                continue
            if online and not now_online:
                online = False
                offline_since = seen
                await _offline_alert(bot)
            elif not online and now_online:
                online = True
                mins = (time.time() - offline_since) / 60
                await _say(bot, f"💻 Ноутбук снова онлайн. Не было связи около {mins:.0f} мин.\n{_battery_line()}")
                was_plugged = _d["t"].get("plugged")
                low_sent = crit_sent = False
            if not online or state.paused:
                continue

            t = _d["t"]
            pct, plugged = t.get("battery"), t.get("plugged")
            if pct is not None:
                if was_plugged is True and plugged is False:
                    await _say(bot, f"🔌 Зарядку отключили. Заряд {int(pct)}%.")
                elif was_plugged is False and plugged is True:
                    await _say(bot, f"🔌 Зарядка подключена. Заряд {int(pct)}%.")
                    low_sent = crit_sent = False
                was_plugged = plugged
                if plugged or pct > BATTERY_LOW + 5:
                    low_sent = crit_sent = False
                else:
                    if pct <= BATTERY_CRIT and not crit_sent:
                        crit_sent = True
                        await _alarm(bot, f"Заряд ноутбука {int(pct)} процентов, он не на зарядке. Скоро выключится.")
                    elif pct <= BATTERY_LOW and not low_sent:
                        low_sent = True
                        await _say(bot, f"🪫 Низкий заряд: {int(pct)}%. Ноутбук не на зарядке.")

            cpu, ram, disk = t.get("cpu", 0), t.get("ram", 0), t.get("disk", 0)
            bad["cpu"] = bad["cpu"] + 1 if cpu >= CPU_LIMIT else 0
            bad["ram"] = bad["ram"] + 1 if ram >= RAM_LIMIT else 0
            now = time.time()
            if bad["cpu"] >= BAD_CHECKS and now - last_sent["cpu"] > COOLDOWN:
                last_sent["cpu"] = now
                await _say(bot, f"🔥 Процессор ноутбука загружен на {cpu:.0f}% уже больше минуты.")
            if bad["ram"] >= BAD_CHECKS and now - last_sent["ram"] > COOLDOWN:
                last_sent["ram"] = now
                await _say(bot, f"🧠 Память ноутбука занята на {ram:.0f}%.")
            if disk >= DISK_LIMIT and now - last_sent["disk"] > COOLDOWN * 4:
                last_sent["disk"] = now
                await _say(bot, f"💾 Диск ноутбука заполнен на {disk:.0f}%.")
        except Exception:
            log.exception("remote monitor error")


async def start(bot) -> list:
    """Запускает приём данных от агента и мониторинг. Возвращает задачи (хранить ссылки!)."""
    if not _key():
        log.warning("AGENT_KEY не задан в .env: связь с ноутбуком выключена")
        return []
    _load()
    app = web.Application(client_max_size=1024 * 1024)
    app.router.add_post("/hb", _heartbeat)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("Приём данных от ноутбука на порту %s", PORT)
    return [asyncio.create_task(_monitor(bot))]
