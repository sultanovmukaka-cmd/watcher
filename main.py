import asyncio
import logging
import socket
import sys

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (
    BotCommand, BufferedInputFile, CallbackQuery, InlineKeyboardButton,
    InlineKeyboardMarkup, KeyboardButton, Message, ReplyKeyboardMarkup,
)
from dotenv import load_dotenv

load_dotenv()

from watcher.config import settings  # noqa: E402
from watcher import brain  # noqa: E402
from watcher.alert import alert  # noqa: E402
from watcher import remote  # noqa: E402
from watcher.quiet import mode_text, set_quiet  # noqa: E402
from watcher.database import init_db  # noqa: E402
from watcher.state import state  # noqa: E402
from watcher.summary import build_summary, summary_loop  # noqa: E402
from watcher.system import news_text  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[logging.FileHandler("watcher.log", encoding="utf-8")] + ([logging.StreamHandler()] if sys.stderr else []),
)
log = logging.getLogger("watcher")

bot = Bot(token=settings.bot_token)
dp = Dispatcher()

MENU = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🔋 Батарея"), KeyboardButton(text="💻 ПК")],
        [KeyboardButton(text="📰 Новости"), KeyboardButton(text="📊 Статус")],
        [KeyboardButton(text="📸 Скрин"), KeyboardButton(text="⏻ Выключить")],
        [KeyboardButton(text="🔕 Тихо"), KeyboardButton(text="🔔 Громко")],
        [KeyboardButton(text="🚶 Ушёл"), KeyboardButton(text="🏠 Дома")],
    ],
    resize_keyboard=True,
)

HELP_TEXT = (
    "/battery - заряд ноутбука\n"
    "/pc - состояние ПК\n"
    "/news - новости\n"
    "/status - статус бота\n"
    "/summary - сводка дня\n"
    "/screenshot - скриншот\n"
    "/shutdown - выключить ноутбук\n"
    "/alert - тест громкой тревоги\n"
    "/quiet [часы] - тихий режим (по умолчанию 2 ч)\n"
    "/loud - вернуть громкий режим\n"
    "/away - режим «Ушёл»: если ноутбук тронут, пришлю фото с камеры и скрин\n"
    "/home - выключить охрану\n"
    "/pause /resume - мониторинг\n"
    "/sources - RSS-источники\n"
    "/models - AI-модели"
)


def authorized(message: Message) -> bool:
    return bool(settings.chat_id and message.chat.id == settings.chat_id)


@dp.message(Command("start"))
async def start(message: Message):
    if not settings.chat_id:
        await message.answer(
            f"Твой Telegram chat_id: {message.chat.id}\n\n"
            "Останови бота, добавь это число в .env как CHAT_ID и запусти снова."
        )
        return
    if not authorized(message):
        return
    await message.answer("WATCHER AI на связи. К вашим услугам.", reply_markup=MENU)


@dp.message(Command("help"))
async def help_cmd(message: Message):
    if authorized(message):
        await message.answer(HELP_TEXT, reply_markup=MENU)


@dp.message(Command("battery"))
async def battery(message: Message):
    if authorized(message):
        await message.answer(remote.battery_text())


@dp.message(Command("pc"))
async def pc(message: Message):
    if authorized(message):
        await message.answer(remote.pc_text())


@dp.message(Command("news"))
async def news(message: Message):
    if authorized(message):
        await message.answer(await news_text(), parse_mode="HTML")


async def send_screenshot(message: Message):
    if remote.send_command("screenshot"):
        await message.answer("📸 Запрос отправлен ноутбуку, скрин придёт через несколько секунд.")
    else:
        await message.answer(remote.offline_text())


@dp.message(Command("screenshot"))
async def screenshot(message: Message):
    if authorized(message):
        await send_screenshot(message)


@dp.message(Command("alert"))
async def alert_cmd(message: Message):
    if authorized(message):
        await alert(bot, message.chat.id, "Тестовая тревога. Всё в порядке, это проверка.")


def parse_hours(arg) -> float:
    try:
        return min(max(float(str(arg or "").replace(",", ".").strip()), 0.25), 12.0)
    except ValueError:
        return 2.0


async def go_quiet(message: Message, arg=None):
    h = parse_hours(arg)
    set_quiet(h)
    await message.answer(
        f"🔕 Тихий режим на {h:g} ч. Громких тревог не будет, всё придёт тихими сообщениями. Вернуть: /loud",
        disable_notification=True,
    )


async def go_loud(message: Message):
    set_quiet(0)
    await message.answer("🔔 Громкий режим включён. Тревоги снова со звуком.")


@dp.message(Command("quiet"))
async def quiet_cmd(message: Message):
    if authorized(message):
        parts = (message.text or "").split(maxsplit=1)
        await go_quiet(message, parts[1] if len(parts) > 1 else None)


@dp.message(Command("loud"))
async def loud_cmd(message: Message):
    if authorized(message):
        await go_loud(message)


async def go_away(message: Message):
    remote.set_away(True)
    text = (
        f"🔒 Охрана включится через {remote.ARM_DELAY} сек. Закрой ноутбук или отойди.\n"
        "Если его тронут, пришлю фото с камеры, скрин и состояние зарядки.\n"
        "Выключить: /home"
    )
    if not remote.is_online():
        text += "\n⚠️ Ноутбук сейчас оффлайн, охрана начнёт работать, когда он выйдет на связь."
    await message.answer(text)


async def go_home(message: Message):
    remote.set_away(False)
    await message.answer("🏠 С возвращением. Охрана выключена.")


@dp.message(Command("away"))
async def away_cmd(message: Message):
    if authorized(message):
        await go_away(message)


@dp.message(Command("home"))
async def home_cmd(message: Message):
    if authorized(message):
        await go_home(message)


@dp.message(Command("shutdown"))
async def shutdown_cmd(message: Message):
    if not authorized(message):
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Да, выключить", callback_data="sd:confirm"),
        InlineKeyboardButton(text="✖️ Отмена", callback_data="sd:no"),
    ]])
    await message.answer("Выключить ноутбук?", reply_markup=kb)


def cb_authorized(cb: CallbackQuery) -> bool:
    return bool(settings.chat_id and cb.message and cb.message.chat.id == settings.chat_id)


@dp.callback_query(F.data == "sd:confirm")
async def shutdown_confirm(cb: CallbackQuery):
    if not cb_authorized(cb):
        return await cb.answer()
    ok = remote.send_command("shutdown")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⛔ Отменить выключение", callback_data="sd:cancel")]])
    if ok:
        await cb.message.edit_text(f"Выключение через {remote.SHUTDOWN_DELAY} сек. Можно отменить:", reply_markup=kb)
    else:
        await cb.message.edit_text("Ноутбук оффлайн, команду отправить не получилось.")
    await cb.answer()


@dp.callback_query(F.data == "sd:cancel")
async def shutdown_cancel(cb: CallbackQuery):
    if not cb_authorized(cb):
        return await cb.answer()
    ok = remote.send_command("cancel_shutdown")
    await cb.message.edit_text("Команда отмены отправлена ноутбуку." if ok else "Ноутбук оффлайн, отменить не получилось.")
    await cb.answer()


@dp.callback_query(F.data == "sd:no")
async def shutdown_no(cb: CallbackQuery):
    if not cb_authorized(cb):
        return await cb.answer()
    await cb.message.edit_text("Хорошо, ноутбук остаётся включённым.")
    await cb.answer()


@dp.message(Command("summary"))
async def summary(message: Message):
    if authorized(message):
        await message.answer(await build_summary(), parse_mode="HTML")


@dp.message(Command("models"))
async def models(message: Message):
    if authorized(message):
        await message.answer(await brain.list_models() if brain.enabled() else "AI_API_KEY не задан.")


@dp.message(Command("status"))
async def status(message: Message):
    if authorized(message):
        await message.answer(state.status_text() + "\n" + remote.status_text() + "\n" + mode_text())


@dp.message(Command("pause"))
async def pause(message: Message):
    if authorized(message):
        state.paused = True
        await message.answer("Мониторинг приостановлен. Бот остаётся на связи.")


@dp.message(Command("resume"))
async def resume(message: Message):
    if authorized(message):
        state.paused = False
        await message.answer("Мониторинг возобновлён.")


@dp.message(Command("sources"))
async def sources(message: Message):
    if authorized(message):
        lines = [f"{i}. {url}" for i, url in enumerate(settings.rss_urls, 1)]
        await message.answer("RSS-источники:\n" + ("\n".join(lines) if lines else "Список пуст."))


# ---- Кнопки меню (до free_text, иначе они уйдут в AI) ----

@dp.message(F.text == "🔋 Батарея")
async def btn_battery(message: Message):
    if authorized(message):
        await message.answer(remote.battery_text())


@dp.message(F.text == "💻 ПК")
async def btn_pc(message: Message):
    if authorized(message):
        await message.answer(remote.pc_text())


@dp.message(F.text == "📰 Новости")
async def btn_news(message: Message):
    if authorized(message):
        await message.answer(await news_text(), parse_mode="HTML")


@dp.message(F.text == "📊 Статус")
async def btn_status(message: Message):
    if authorized(message):
        await message.answer(state.status_text() + "\n" + remote.status_text() + "\n" + mode_text())


@dp.message(F.text == "📸 Скрин")
async def btn_screen(message: Message):
    if authorized(message):
        await send_screenshot(message)


@dp.message(F.text == "⏻ Выключить")
async def btn_off(message: Message):
    await shutdown_cmd(message)


@dp.message(F.text == "🔕 Тихо")
async def btn_quiet(message: Message):
    if authorized(message):
        await go_quiet(message)


@dp.message(F.text == "🔔 Громко")
async def btn_loud(message: Message):
    if authorized(message):
        await go_loud(message)


@dp.message(F.text == "🚶 Ушёл")
async def btn_away(message: Message):
    if authorized(message):
        await go_away(message)


@dp.message(F.text == "🏠 Дома")
async def btn_home(message: Message):
    if authorized(message):
        await go_home(message)


# Обычный текст: AI-мозг, если задан AI_API_KEY, иначе простые ключевые слова
@dp.message(F.text)
async def free_text(message: Message):
    if not authorized(message):
        return
    t = message.text.lower()
    low = t.strip()
    if low == "тихо" or low.startswith("тихо "):
        await go_quiet(message, low[4:])
        return
    if low in ("громко", "loud"):
        await go_loud(message)
        return
    if low in ("ушёл", "ушел", "я ушёл", "я ушел"):
        await go_away(message)
        return
    if low in ("дома", "я дома", "вернулся"):
        await go_home(message)
        return
    if any(w in t for w in ("скрин", "screenshot")):
        await send_screenshot(message)
        return
    if any(w in t for w in ("выключи", "выруби", "shutdown")):
        await message.answer("Для выключения используйте команду /shutdown, там будет подтверждение.")
        return
    if brain.enabled():
        await bot.send_chat_action(message.chat.id, "typing")
        await message.answer(await brain.ask(message.chat.id, message.text))
        return
    if any(w in t for w in ("батаре", "заряд", "зарядк", "battery")):
        await message.answer(remote.battery_text())
    elif any(w in t for w in ("сводк", "summary")):
        await message.answer(await build_summary(), parse_mode="HTML")
    elif any(w in t for w in ("новост", "news")):
        await message.answer(await news_text(), parse_mode="HTML")
    elif any(w in t for w in ("пк", "комп", "ноут", "нагрузк", "cpu", "ram", "диск")):
        await message.answer(remote.pc_text())
    elif any(w in t for w in ("статус", "status")):
        await message.answer(state.status_text() + "\n" + remote.status_text() + "\n" + mode_text())
    elif any(w in t for w in ("привет", "джарвис", "jarvis", "hello")):
        await message.answer("Слушаю. Спросите про батарею, ПК или новости.", reply_markup=MENU)
    else:
        await message.answer("Не понял команду. Попробуйте: /help")


@dp.errors()
async def on_error(event):
    log.exception("Unhandled error", exc_info=event.exception)
    return True


async def main():
    if not settings.bot_token:
        raise RuntimeError("Добавь BOT_TOKEN в файл .env")
    await init_db()
    await bot.set_my_commands([
        BotCommand(command="help", description="Список команд"),
        BotCommand(command="battery", description="Заряд ноутбука"),
        BotCommand(command="pc", description="Состояние ПК"),
        BotCommand(command="news", description="Свежие новости"),
        BotCommand(command="status", description="Статус бота"),
        BotCommand(command="summary", description="Сводка дня"),
        BotCommand(command="screenshot", description="Скриншот экрана"),
        BotCommand(command="alert", description="Тест громкой тревоги"),
        BotCommand(command="quiet", description="Тихий режим"),
        BotCommand(command="loud", description="Громкий режим"),
        BotCommand(command="away", description="Я ушёл: включить охрану"),
        BotCommand(command="home", description="Я дома: выключить охрану"),
        BotCommand(command="shutdown", description="Выключить ноутбук"),
        BotCommand(command="models", description="Доступные AI-модели"),
        BotCommand(command="pause", description="Пауза мониторинга"),
        BotCommand(command="resume", description="Возобновить"),
        BotCommand(command="sources", description="RSS-источники"),
    ])
    log.info("WATCHER AI starting")
    tasks = await remote.start(bot)  # приём данных от ноутбука; храним ссылки на задачи
    tasks.append(asyncio.create_task(summary_loop(bot)))
    try:
        await dp.start_polling(bot)
    finally:
        for t in tasks:
            t.cancel()


_lock = None


def single_instance():
    """Не даёт запустить второго бота (иначе Telegram выдаст конфликт токена)."""
    global _lock
    _lock = socket.socket()
    try:
        _lock.bind(("127.0.0.1", 47651))
    except OSError:
        raise SystemExit("WATCHER AI уже запущен. Закрой старый экземпляр (Диспетчер задач -> pythonw.exe / python.exe).")


if __name__ == "__main__":
    single_instance()
    asyncio.run(main())
