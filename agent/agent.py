"""WATCHER agent: работает на ноутбуке (Windows).
Каждые ~10 секунд шлёт на сервер данные (заряд, нагрузка) и забирает команды.
Фото с камеры и скриншоты отправляет прямо в Telegram, на сервер они не попадают.
Охрана («Ушёл») тоже работает здесь, поэтому ей не нужен интернет до момента отправки отчёта."""
from __future__ import annotations

import asyncio
import ctypes
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import aiohttp
import psutil
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
load_dotenv(HERE / ".env")

SERVER_URL = os.getenv("SERVER_URL", "").rstrip("/")
AGENT_KEY = os.getenv("AGENT_KEY", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHAT_ID = os.getenv("CHAT_ID", "")
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "")

HEARTBEAT = 10        # секунд между сигналами серверу
SHUTDOWN_DELAY = 30   # секунд до выключения по команде
ARM_DELAY = 30        # пауза после команды «Ушёл»
POLL = 2              # как часто проверять активность
ACTIVE_IDLE = 3       # «кто-то работает», если ввод был меньше стольких секунд назад
SLEEP_GAP = 20        # пропуск опроса дольше этого значит, что ноутбук спал
REPORT_EVERY = 90
MAX_REPORTS = 6

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[logging.FileHandler(HERE / "agent.log", encoding="utf-8")] + ([logging.StreamHandler()] if sys.stderr else []),
)
log = logging.getLogger("agent")

away = False      # режим «Ушёл», приходит с сервера
quiet = False     # тихий режим, приходит с сервера
acked: set = set()
done_ids: deque = deque(maxlen=100)
_tasks: set = set()


# ---------- подпись ----------
def sign(msg: bytes) -> str:
    return hmac.new(AGENT_KEY.encode(), msg, hashlib.sha256).hexdigest()


# ---------- датчики ----------
def telemetry() -> dict:
    b = psutil.sensors_battery()
    return {
        "battery": None if b is None else int(b.percent),
        "plugged": None if b is None else bool(b.power_plugged),
        "cpu": psutil.cpu_percent(None),
        "ram": psutil.virtual_memory().percent,
        "disk": psutil.disk_usage(Path.home().anchor or "/").percent,
        "uptime_min": int((time.time() - psutil.boot_time()) / 60),
    }


def _plugged():
    b = psutil.sensors_battery()
    return None if b is None else bool(b.power_plugged)


def charger_text() -> str:
    b = psutil.sensors_battery()
    if b is None:
        return "🔋 Батарея: нет данных"
    return f"🔋 Заряд {int(b.percent)}%, {'на зарядке 🔌' if b.power_plugged else 'не на зарядке'}"


def idle_seconds() -> float:
    """Сколько секунд не было ввода с клавиатуры или мыши (Windows)."""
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


def capture_screen() -> bytes:
    import mss
    import mss.tools
    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[0])
        return mss.tools.to_png(shot.rgb, shot.size)


def is_black(png: bytes) -> bool:
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(png)).convert("L").resize((64, 36))
        return im.getextrema()[1] <= 8
    except Exception:
        return False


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


# ---------- Telegram (отправка напрямую) ----------
async def tg(method: str, data: dict, files: dict | None = None) -> None:
    form = aiohttp.FormData()
    for k, v in data.items():
        form.add_field(k, "true" if v is True else "false" if v is False else str(v))
    for k, (name, content, ctype) in (files or {}).items():
        form.add_field(k, content, filename=name, content_type=ctype)
    async with aiohttp.ClientSession() as s:
        async with s.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", data=form,
                          timeout=aiohttp.ClientTimeout(total=60)) as r:
            if r.status != 200:
                raise RuntimeError(f"telegram {method}: {r.status} {(await r.text())[:120]}")


async def send_text(text: str, silent: bool = False) -> None:
    await tg("sendMessage", {"chat_id": CHAT_ID, "text": text, "disable_notification": silent})


async def send_photo(content: bytes, filename: str, caption: str, silent: bool = False) -> None:
    ctype = "image/jpeg" if filename.endswith(".jpg") else "image/png"
    await tg("sendPhoto", {"chat_id": CHAT_ID, "caption": caption, "disable_notification": silent},
             {"photo": (filename, content, ctype)})


async def retry(factory, tries: int = 6, pause: int = 8) -> bool:
    """После пробуждения сеть появляется не сразу, поэтому отправку повторяем."""
    for attempt in range(tries):
        try:
            await factory()
            return True
        except Exception as exc:
            log.warning("send attempt %s failed: %s", attempt + 1, exc)
            await asyncio.sleep(pause)
    return False


async def push(text: str) -> None:
    if not NTFY_TOPIC:
        return
    payload = {"topic": NTFY_TOPIC, "title": "WATCHER: охрана", "message": text, "priority": 5, "tags": ["rotating_light"]}
    try:
        async with aiohttp.ClientSession() as s:
            await s.post("https://ntfy.sh", json=payload, timeout=aiohttp.ClientTimeout(total=15))
    except Exception:
        log.exception("ntfy error")


# ---------- команды с сервера ----------
async def run_command(cmd: str) -> None:
    try:
        if cmd == "screenshot":
            png = await asyncio.to_thread(capture_screen)
            cap = "🖥 Экран" + (" (экран заблокирован, снимок чёрный)" if is_black(png) else "")
            await retry(lambda: send_photo(png, "screen.png", cap))
        elif cmd == "shutdown":
            subprocess.run(["shutdown", "/s", "/t", str(SHUTDOWN_DELAY)], check=False)
            await retry(lambda: send_text(f"⏻ Выключаю ноутбук через {SHUTDOWN_DELAY} сек."))
        elif cmd == "cancel_shutdown":
            r = subprocess.run(["shutdown", "/a"], capture_output=True)
            text = "✅ Выключение отменено." if r.returncode == 0 else "Нечего отменять: выключение не запланировано."
            await retry(lambda: send_text(text))
        else:
            log.warning("unknown command: %s", cmd)
    except Exception:
        log.exception("command error: %s", cmd)


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


async def heartbeat(session: aiohttp.ClientSession) -> None:
    global away, quiet
    body = json.dumps({"t": await asyncio.to_thread(telemetry), "acked": sorted(acked)}).encode()
    ts, nonce = str(int(time.time())), secrets.token_hex(12)
    headers = {"X-Ts": ts, "X-Nonce": nonce, "X-Sig": sign(f"{ts}.{nonce}.".encode() + body),
               "Content-Type": "application/json"}
    async with session.post(SERVER_URL + "/hb", data=body, headers=headers,
                            timeout=aiohttp.ClientTimeout(total=15)) as r:
        rb = await r.read()
        if r.status != 200:
            raise RuntimeError(f"сервер ответил {r.status}")
        rts, rsig = r.headers.get("X-Ts", ""), r.headers.get("X-Sig", "")
    if not rts.isdigit() or abs(time.time() - int(rts)) > 60:
        raise RuntimeError("ответ сервера с неверным временем")
    if not hmac.compare_digest(sign(f"{rts}.{nonce}.".encode() + rb), rsig):
        raise RuntimeError("подпись ответа неверна (проверь AGENT_KEY)")

    data = json.loads(rb)
    acked.clear()  # сервер принял подтверждения
    away = bool(data.get("away"))
    quiet = bool(data.get("quiet"))
    for c in data.get("commands", []):
        cid = int(c["id"])
        if cid not in done_ids:
            done_ids.append(cid)
            _spawn(run_command(str(c.get("cmd", ""))))
        acked.add(cid)


# ---------- охрана ----------
async def report(reason: str) -> None:
    cam_task = asyncio.create_task(asyncio.to_thread(webcam_jpg))  # снимаем сразу, пока человек у камеры
    try:
        shot = await asyncio.to_thread(capture_screen)
    except Exception:
        log.exception("guard screenshot error")
        shot = None
    shot_ok = bool(shot) and not is_black(shot)

    text = f"🚨 Ноутбук трогают! {reason}\n🕐 {time.strftime('%H:%M:%S')}\n{charger_text()}"
    if shot and not shot_ok:
        text += "\n🖥 Экран заблокирован (скриншот чёрный)"
    silent = quiet
    if not silent:
        await push(f"Ноутбук трогают! {reason}")

    await retry(lambda: send_text(text, silent))
    if shot_ok:
        await retry(lambda: send_photo(shot, "screen.png", "🖥 Экран", True))

    cam, err = await cam_task
    for _ in range(5):
        if cam:
            break
        await asyncio.sleep(4)
        cam, err = await asyncio.to_thread(webcam_jpg)
    if cam:
        await retry(lambda: send_photo(cam, "cam.jpg", "📷 Кто за ноутбуком", silent))
    else:
        await retry(lambda: send_text(f"📷 Камера не дала кадр: {err}", True))


async def guard_loop() -> None:
    prev_away = False
    arm_at = 0.0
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
            if away and not prev_away:
                arm_at = now + ARM_DELAY
                reports = 0
            prev_away = away
            new_plugged = _plugged()
            if not away or now < arm_at:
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
                await report(reason)
        except Exception:
            log.exception("guard error")


# ---------- запуск ----------
_lock = None


def single_instance() -> None:
    global _lock
    _lock = socket.socket()
    try:
        _lock.bind(("127.0.0.1", 47652))
    except OSError:
        raise SystemExit("Агент уже запущен.")


async def main() -> None:
    missing = [n for n, v in (("SERVER_URL", SERVER_URL), ("AGENT_KEY", AGENT_KEY),
                              ("BOT_TOKEN", BOT_TOKEN), ("CHAT_ID", CHAT_ID)) if not v]
    if missing:
        raise SystemExit("Заполни в agent/.env: " + ", ".join(missing))
    psutil.cpu_percent(None)
    log.info("Агент запущен, сервер: %s", SERVER_URL)
    guard = asyncio.create_task(guard_loop())
    fails = 0
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                await heartbeat(session)
                if fails:
                    log.info("связь с сервером восстановлена")
                fails = 0
            except Exception as exc:
                fails += 1
                if fails == 1 or fails % 30 == 0:
                    log.warning("нет связи с сервером (%s): %s", fails, exc)
            await asyncio.sleep(HEARTBEAT)
    guard.cancel()


if __name__ == "__main__":
    single_instance()
    asyncio.run(main())
