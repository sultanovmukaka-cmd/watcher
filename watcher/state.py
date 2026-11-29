from dataclasses import dataclass
from datetime import datetime

@dataclass
class RuntimeState:
    paused: bool = False
    started_at: datetime = datetime.now()
    last_pc_check: str = "Ещё не выполнялась"
    last_web_check: str = "Ещё не выполнялась"
    last_error: str = "Нет"

    def status_text(self):
        return (
            "WATCHER AI — статус\n"
            f"Работа: {'приостановлена' if self.paused else 'активна'}\n"
            f"Запущен: {self.started_at:%Y-%m-%d %H:%M:%S}\n"
            f"Последняя проверка ПК: {self.last_pc_check}\n"
            f"Последняя проверка интернета: {self.last_web_check}\n"
            f"Последняя ошибка: {self.last_error}"
        )

state = RuntimeState()
