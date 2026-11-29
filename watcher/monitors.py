import asyncio
import logging
import socket
import time
from pathlib import Path

import psutil

from watcher.alert import notify
from watcher.config import settings
from watcher.state import state

log = logging.getLogger("watcher.monitors")

# ---- Настройки (меняй под себя) ----
BATTERY_LOW = 20        # % - предупреждение (обычное сообщение)
BATTERY_CRIT = 8        # % - тревога: звонок, если не вышло - сирена + сообщения
CPU_LIMIT = 90          # % нагрузки процессора
RAM_LIMIT = 90          # % занятой памяти
DISK_LIMIT = 95         # % занятого диска
CHECK_EVERY = 30        # секунд между проверками
BAD_CHECKS = 3          # сколько проверок подряд должно быть плохо, чтобы бить тревогу
COOLDOWN = 15 * 60      # секунд: не повторять одно и то же предупреждение чаще


async def _say(bot, text: str) -> None:
    if not settings.chat_id:
        return
    try:
        await bot.send_message(settings.chat_id, text, disable_notification=True)
    except Exception:
        log.exception("send error")


async def _alarm(bot, text: str) -> None:
    if not settings.chat_id:
        return
    try:
        await notify(bot, settings.chat_id, text)
    except Exception:
        log.exception("notify error")


# ---------------- Батарея ----------------
async def battery_monitor(bot):
    was_plugged = None
    low_sent = False
    crit_sent = False
    while True:
        try:
            batt = psutil.sensors_battery()
            if batt is not None and not state.paused:
                pct = int(batt.percent)
                plugged = bool(batt.power_plugged)

                if was_plugged is True and not plugged:
                    await _say(bot, f"🔌 Зарядку отключили. Заряд {pct}%.")
                elif was_plugged is False and plugged:
                    await _say(bot, f"🔌 Зарядка подключена. Заряд {pct}%.")
                    low_sent = crit_sent = False
                was_plugged = plugged

                if plugged or pct > BATTERY_LOW + 5:
                    low_sent = crit_sent = False
                elif not plugged:
                    if pct <= BATTERY_CRIT and not crit_sent:
                        crit_sent = True
                        await _alarm(bot, f"Заряд ноутбука {pct} процентов, он не на зарядке. Скоро выключится.")
                    elif pct <= BATTERY_LOW and not low_sent:
                        low_sent = True
                        await _say(bot, f"🪫 Низкий заряд: {pct}%. Ноутбук не на зарядке.")
        except Exception:
            log.exception("battery_monitor error")
        await asyncio.sleep(CHECK_EVERY)


# ---------------- Компьютер ----------------
def _top_memory_process() -> str:
    best, best_mem = "", 0.0
    for p in psutil.process_iter(["name", "memory_percent"]):
        try:
            m = p.info["memory_percent"] or 0.0
            if m > best_mem:
                best, best_mem = p.info["name"] or "?", m
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return f"{best} ({best_mem:.0f}% памяти)" if best else "неизвестно"


async def computer_monitor(bot):
    psutil.cpu_percent(None)  # прогрев
    bad = {"cpu": 0, "ram": 0}
    last_sent = {"cpu": 0.0, "ram": 0.0, "disk": 0.0}
    while True:
        try:
            if not state.paused:
                now = time.time()
                cpu = psutil.cpu_percent(None)
                ram = psutil.virtual_memory().percent
                disk = psutil.disk_usage(Path.home().anchor or "/").percent

                bad["cpu"] = bad["cpu"] + 1 if cpu >= CPU_LIMIT else 0
                bad["ram"] = bad["ram"] + 1 if ram >= RAM_LIMIT else 0

                if bad["cpu"] >= BAD_CHECKS and now - last_sent["cpu"] > COOLDOWN:
                    last_sent["cpu"] = now
                    await _say(bot, f"🔥 Процессор загружен на {cpu:.0f}% уже больше минуты.")
                if bad["ram"] >= BAD_CHECKS and now - last_sent["ram"] > COOLDOWN:
                    last_sent["ram"] = now
                    await _say(bot, f"🧠 Память занята на {ram:.0f}%. Больше всего берёт: {_top_memory_process()}.")
                if disk >= DISK_LIMIT and now - last_sent["disk"] > COOLDOWN * 4:
                    last_sent["disk"] = now
                    await _say(bot, f"💾 Диск заполнен на {disk:.0f}%. Пора освободить место.")
        except Exception:
            log.exception("computer_monitor error")
        await asyncio.sleep(CHECK_EVERY)


# ---------------- Интернет ----------------
def _online() -> bool:
    for host in (("1.1.1.1", 53), ("8.8.8.8", 53)):
        try:
            socket.create_connection(host, timeout=3).close()
            return True
        except OSError:
            continue
    return False


async def internet_monitor(bot):
    """Пока интернета нет, бот не может ничего отправить. Поэтому сообщаем, когда он вернулся."""
    down_since = None
    fails = 0
    while True:
        try:
            if not state.paused:
                ok = await asyncio.to_thread(_online)
                if ok:
                    if down_since is not None:
                        minutes = (time.time() - down_since) / 60
                        if minutes >= 1:
                            await _say(bot, f"🌐 Интернет вернулся. Не было связи около {minutes:.0f} мин.")
                        down_since = None
                    fails = 0
                else:
                    fails += 1
                    if fails >= 2 and down_since is None:
                        down_since = time.time() - fails * 10
        except Exception:
            log.exception("internet_monitor error")
        await asyncio.sleep(10)