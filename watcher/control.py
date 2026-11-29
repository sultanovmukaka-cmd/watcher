import asyncio
import subprocess
import sys

SHUTDOWN_DELAY = 30  # секунд на отмену


def screenshot_png() -> bytes:
    import mss
    import mss.tools

    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[0])  # все мониторы
        return mss.tools.to_png(shot.rgb, shot.size)


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=15)


async def schedule_shutdown() -> bool:
    if sys.platform == "win32":
        cmd = ["shutdown", "/s", "/t", str(SHUTDOWN_DELAY), "/c", "WATCHER AI: выключение по команде из Telegram"]
    else:
        cmd = ["shutdown", "-h", "+1"]
    return (await asyncio.to_thread(_run, cmd)).returncode == 0


async def cancel_shutdown() -> bool:
    cmd = ["shutdown", "/a"] if sys.platform == "win32" else ["shutdown", "-c"]
    return (await asyncio.to_thread(_run, cmd)).returncode == 0
