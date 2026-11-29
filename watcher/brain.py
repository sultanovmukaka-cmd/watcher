import logging
import re
from collections import defaultdict, deque

from openai import AsyncOpenAI

from watcher.config import settings
from watcher.state import state
from watcher.system import battery_text, news_plain, pc_text

log = logging.getLogger("watcher.brain")

SYSTEM = (
    "Ты WATCHER AI — личный ассистент в стиле Джарвиса, живёшь в Telegram и следишь за ноутбуком владельца. "
    "Отвечай по-русски, коротко и по делу, вежливо, с лёгкой ноткой Джарвиса (без перегиба). "
    "Данные о ноутбуке и новостях бери ТОЛЬКО через инструменты, ничего не выдумывай. "
    "Если инструмент вернул ссылки на новости — пересказывай заголовки своими словами и давай ссылки. "
    "Выключение ПК и скриншот ты сам не выполняешь: для них есть команды /shutdown и /screenshot, подскажи их. Если просят что-то другое, чего у тебя нет, честно скажи, что не умеешь. "
    "Пиши простым текстом для Telegram: без markdown, таблиц, звёздочек и заголовков, не длиннее 5-6 строк. "
    "Ты не знаешь точных цен, лимитов, лицензий и названий моделей/сервисов ИИ и не видишь настройки владельца: "
    "не выдумывай, скажи, что не уверен, и посоветуй проверить на сайте сервиса."
)

TOOLS = [
    {"type": "function", "function": {"name": "get_battery", "description": "Заряд батареи ноутбука, подключена ли зарядка, оставшееся время.", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_pc_status", "description": "Нагрузка CPU, использование RAM и диска, аптайм, батарея.", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_news", "description": "Свежие заголовки из RSS-источников владельца.", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_bot_status", "description": "Статус самого бота: пауза, время запуска, последние проверки и ошибки.", "parameters": {"type": "object", "properties": {}}}},
]

client = AsyncOpenAI(api_key=settings.ai_api_key, base_url=settings.ai_base_url) if settings.ai_api_key else None
history = defaultdict(lambda: deque(maxlen=10))


PREFERRED = (
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
)
SKIP = ("whisper", "guard", "tts", "orpheus", "compound", "embed", "safeguard")
_model = None


def clean(text: str) -> str:
    """Убирает markdown, который Telegram показывает как мусор (**, ###, таблицы)."""
    lines = []
    for line in text.splitlines():
        st = line.strip()
        if re.fullmatch(r"\|?[\s:|-]+\|?", st) and "-" in st:
            continue  # разделитель таблицы
        if st.startswith("|"):
            cells = [c.strip() for c in st.strip("|").split("|") if c.strip()]
            line = " — ".join(cells)
        line = re.sub(r"^\s*#+\s*", "", line)
        lines.append(line)
    return re.sub(r"\*\*|__|`", "", "\n".join(lines)).strip()


async def list_models() -> str:
    try:
        ids = sorted(m.id for m in (await client.models.list()).data)
    except Exception as exc:
        return f"Не удалось получить список моделей: {str(exc)[:150]}"
    return "Модели, доступные твоему ключу:\n" + "\n".join(ids) + f"\n\nСейчас используется: {_model or settings.ai_model}"


def enabled() -> bool:
    return client is not None


async def resolve_model() -> str:
    """Берёт AI_MODEL, если она существует у провайдера; иначе подбирает рабочую сама."""
    global _model
    if _model:
        return _model
    try:
        ids = [m.id for m in (await client.models.list()).data]
    except Exception:
        log.warning("Не удалось получить список моделей, использую AI_MODEL=%s", settings.ai_model)
        _model = settings.ai_model
        return _model
    if settings.ai_model in ids:
        _model = settings.ai_model
    else:
        _model = next((m for m in PREFERRED if m in ids), None) or next(
            (m for m in ids if not any(x in m for x in SKIP)), settings.ai_model
        )
        log.warning("Модель %s недоступна, использую %s", settings.ai_model, _model)
    return _model


async def run_tool(name: str) -> str:
    if name == "get_battery":
        return battery_text()
    if name == "get_pc_status":
        return await pc_text()
    if name == "get_news":
        return await news_plain()
    if name == "get_bot_status":
        return state.status_text()
    return f"Неизвестный инструмент: {name}"


async def ask(chat_id: int, text: str) -> str:
    msgs = [{"role": "system", "content": SYSTEM}] + list(history[chat_id]) + [{"role": "user", "content": text}]
    try:
        for _ in range(5):  # защита от бесконечного цикла инструментов
            model = await resolve_model()
            extra = {"reasoning_effort": "low"} if model.startswith("openai/gpt-oss") else {}
            resp = await client.chat.completions.create(
                model=model, messages=msgs, tools=TOOLS, max_tokens=1500, **extra
            )
            m = resp.choices[0].message
            if not m.tool_calls:
                break
            msgs.append({
                "role": "assistant",
                "content": m.content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"}}
                    for tc in m.tool_calls
                ],
            })
            for tc in m.tool_calls:
                msgs.append({"role": "tool", "tool_call_id": tc.id, "content": await run_tool(tc.function.name)})
        answer = clean(m.content or "") or "Не удалось сформулировать ответ."
    except Exception as exc:
        log.exception("AI error")
        state.last_error = str(exc)[:200]
        return "Мозг временно недоступен. Проверьте ключ, модель и интернет, сэр."
    history[chat_id].append({"role": "user", "content": text})
    history[chat_id].append({"role": "assistant", "content": answer})
    return answer
