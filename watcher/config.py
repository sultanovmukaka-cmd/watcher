import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

@dataclass
class Settings:
    bot_token: str = os.getenv("BOT_TOKEN", "").strip()
    chat_id: int = int(os.getenv("CHAT_ID", "0") or "0")
    rss_urls: list = None
    check_interval: int = int(os.getenv("CHECK_INTERVAL", "60"))
    cpu_limit: int = int(os.getenv("CPU_LIMIT", "90"))
    ram_limit: int = int(os.getenv("RAM_LIMIT", "90"))
    disk_limit: int = int(os.getenv("DISK_LIMIT", "90"))
    ai_api_key: str = os.getenv("AI_API_KEY", "").strip()
    ai_base_url: str = os.getenv("AI_BASE_URL", "https://api.groq.com/openai/v1").strip()
    ai_model: str = os.getenv("AI_MODEL", "openai/gpt-oss-20b").strip()
    summary_time: str = os.getenv("SUMMARY_TIME", "08:00").strip()
    schedule_file: str = os.getenv("SCHEDULE_FILE", "schedule.txt").strip()
    battery_low: int = int(os.getenv("BATTERY_LOW", "20"))
    battery_critical: int = int(os.getenv("BATTERY_CRITICAL", "10"))

    def __post_init__(self):
        raw = os.getenv("RSS_URLS", "")
        self.rss_urls = [item.strip() for item in raw.split(",") if item.strip()]

settings = Settings()
