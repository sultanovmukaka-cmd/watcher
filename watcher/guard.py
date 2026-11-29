"""Режим «Ушёл»: если ноутбук начали использовать (открыли, проснулся, кто-то нажал клавишу
или сменилась зарядка), бот присылает фото с веб-камеры, скриншот и состояние зарядки."""
from __future__ import annotations

import asyncio
import ctypes
import io
import json
import logging
import time
from pathlib import Path

import psutil
from aiogram.types import BufferedInputFile

from watcher.alert import push
from watcher.config import settings
from watcher.control import screenshot_png
from watcher.quiet import is_quiet

log = logging.getLogger("watcher.guard")

_FILE = Path("guard.json")
ARM_DELAY = 30        # секунд после «Ушёл», чтобы ты успел закрыть ноутбук
POLL = 2              # как часто проверять активность, секунд
ACTIVE_IDLE = 3       # «кто-то работает», если не было ввода меньше стольких секунд
SLEEP_GAP = 20        # если опрос пропустил столько секунд, ноутбук спал и проснулся
REPORT_EVERY = 90     # не чаще одного отчёта в столько секунд
MAX_REPORTS = 6       # не больше стольких отчётов за одну «охрану»


# ---------- состояние ----------
def _load() -> dict:
    try:
        return json.loads(_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"armed": False, "arm_at": 0}


def _save(data: dict) -> None:
    try:
        _FILE.write_text(json.dumps(data), encoding="utf-8")
    except Exception:
        log.exception("guard save error")


def arm() -> None:
    _save({"armed": True, "arm_at": time.time() + ARM_DELAY})


def disarm() -> None:
    _save({"armed": False, "arm_at": 0})


def is_armed() -> bool:
    return bool(_load().get("armed"))


def status_text() -> str:
    d = _load()
    if not d.get("armed"):
        return "🏠 Охрана: выключена"
    if time.time() < d.get("arm_at", 0):
        return "🔒 Охрана: включается..."
    return "🔒 Охрана: включена (режим «Ушёл»)"


# ---------- датчики ----------
def idle_seconds() -> float:
    """Сколько секунд на ноутбуке не было ввода (клавиатура/мышь). Windows."""
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        li = LASTINPUTINFO()
        li.cbSize = ctypes.sizeof(li)
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li))
        now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
        return ((now - li.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return 9999.0


def webcam_jpg():
    """Фото с веб-камеры. Возвращает (jpeg или None, причина неудачи)."""
    try:
        import cv2
    except ImportError:
        return None, "не установлен opencv-python (pip install opencv-python)"
    last_err = "камера не открылась"
    for backend, name in ((cv2.CAP_DSHOW, "DSHOW"), (cv2.CAP_MSMF, "MSMF"), (cv2.CAP_ANY, "ANY")):
        for index in (0, 1):
            cap = cv2.VideoCapture(index, backend)
            try:
                if not cap.isOpened():
                    last_err = f"камера {index} не открылась ({name}). Проверь доступ к камере в Windows"
                    continue
                frame = None
                for _ in range(10):  # прогрев, чтобы кадр не был тёмным
                    ok, f = cap.read()
                    if ok and f is not None:
                        frame = f
                    time.sleep(0.12)
                if frame is None:
                    last_err = f"камера {index} открылась, но кадра нет ({name})"
                    continue
                ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                if ok:
                    return buf.tobytes(), ""
            except Exception as exc:
                last_err = str(exc)[:100]
            finally:
                cap.release()
    return None, last_err


def _is_black(png: bytes) -> bool:
    """Экран блокировки часто снимается чёрным. Такой кадр присылать нет смысла."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(png)).convert("L").resize((64, 36))
        return im.getextrema()[1] <= 8
    except Exception:
        return False


def _charger_text() -> str:
    b = psutil.sensors_battery()
    if b is None:
        return "🔋 Батарея: нет данных"
    return f"🔋 Заряд {int(b.percent)}%, {'на зарядке 🔌' if b.power_plugged else 'не на зарядке'}"


def _plugged():
    b = psutil.sensors_battery()
    return None if b is None else bool(b.power_plugged)


# ---------- отчёт ----------
async def _retry(factory, tries: int = 6, pause: int = 8) -> bool:
    """После пробуждения сеть появляется не сразу, поэтому отправку повторяем."""
    for attempt in range(tries):
        try:
            await factory()
            return True
        except Exception:
            log.warning("guard send attempt %s failed", attempt + 1)
            await asyncio.sleep(pause)
    return False


async def _report(bot, reason: str) -> None:
    chat_id = settings.chat_id
    if not chat_id:
        return
    quiet = is_quiet()

    # камеру начинаем снимать сразу и параллельно, пока человек перед ноутбуком
    cam_task = asyncio.create_task(asyncio.to_thread(webcam_jpg))

    try:
        shot = await asyncio.to_thread(screenshot_png)
    except Exception:
        log.exception("guard screenshot error")
        shot = None
    shot_ok = bool(shot) and not _is_black(shot)

    text = f"🚨 Ноутбук трогают! {reason}\n🕐 {time.strftime('%H:%M:%S')}\n{_charger_text()}"
    if shot and not shot_ok:
        text += "\n🖥 Экран заблокирован (скриншот чёрный)"

    if not quiet:
        await push(f"Ноутбук трогают! {reason}", title="WATCHER: охрана")

    # 1) сразу текст (и скрин, если он не чёрный)
    await _retry(lambda: bot.send_message(chat_id, text, disable_notification=quiet))
    if shot_ok:
        await _retry(lambda: bot.send_photo(chat_id, BufferedInputFile(shot, filename="screen.png"),
                                            caption="🖥 Экран", disable_notification=True))

    # 2) фото с камеры. После пробуждения камера может проснуться не сразу, пробуем несколько раз
    cam, err = await cam_task
    for _ in range(5):
        if cam:
            break
        await asyncio.sleep(4)
        cam, err = await asyncio.to_thread(webcam_jpg)

    if cam:
        await _retry(lambda: bot.send_photo(chat_id, BufferedInputFile(cam, filename="cam.jpg"),
                                            caption="📷 Кто за ноутбуком", disable_notification=quiet))
    else:
        await _retry(lambda: bot.send_message(chat_id, f"📷 Камера не дала кадр: {err}", disable_notification=True))


async def guard_monitor(bot):
    last_poll = time.time()
    last_report = 0.0
    reports = 0
    plugged = _plugged()
    while True:
        await asyncio.sleep(POLL)
        now = time.time()
        gap = now - last_poll
        last_poll = now
        try:
            d = _load()
            new_plugged = _plugged()
            if not d.get("armed"):
                reports = 0
                plugged = new_plugged
                continue
            if now < d.get("arm_at", 0):  # пауза после команды «Ушёл»
                plugged = new_plugged
                continue

            reason = None
            if gap > SLEEP_GAP:
                reason = "Ноутбук проснулся (открыли крышку?)."
            elif idle_seconds() < ACTIVE_IDLE:
                reason = "Кто-то нажимает клавиши или двигает мышь."
            elif plugged is not None and new_plugged is not None and new_plugged != plugged:
                reason = "Зарядку подключили." if new_plugged else "Зарядку отключили."
            plugged = new_plugged

            if reason and now - last_report >= REPORT_EVERY and reports < MAX_REPORTS:
                last_report = now
                reports += 1
                await _report(bot, reason)
        except Exception:
            log.exception("guard_monitor error")