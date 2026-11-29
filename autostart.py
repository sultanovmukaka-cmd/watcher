"""Автозапуск WATCHER AI вместе с Windows (без окна консоли).

  py autostart.py install   — включить
  py autostart.py remove    — выключить
"""
import os
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent


def startup_file() -> Path:
    appdata = os.environ.get("APPDATA")
    if sys.platform != "win32" or not appdata:
        raise SystemExit("Автозапуск этим скриптом работает только в Windows.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "WATCHER-AI.vbs"


def pythonw() -> str:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.exists() else exe)


def install():
    vbs = (
        'Set sh = CreateObject("WScript.Shell")\n'
        f'sh.CurrentDirectory = "{PROJECT}"\n'
        f'sh.Run """{pythonw()}"" main.py", 0, False\n'
    )
    f = startup_file()
    f.write_text(vbs, encoding="utf-8")
    print(f"Готово. Бот будет запускаться вместе с Windows: {f}")
    print("Логи пишутся в watcher.log. Остановить: Диспетчер задач -> pythonw.exe -> Снять задачу.")


def remove():
    f = startup_file()
    if f.exists():
        f.unlink()
        print("Автозапуск выключен.")
    else:
        print("Автозапуск и не был включён.")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "install":
        install()
    elif action == "remove":
        remove()
    else:
        print(__doc__)
