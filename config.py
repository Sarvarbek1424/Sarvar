import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    bot_token: str
    gemini_api_key: str
    gemini_model: str
    max_file_size_mb: int
    max_file_size_bytes: int
    max_questions_per_file: int
    db_path: str
    database_url: str

    # Preset choices
    question_count_presets: tuple[int, ...] = (15, 25, 30, 50)
    time_limit_presets: tuple[int, ...] = (10, 15, 30, 45, 60, 120, 300)

    # Telegram Poll API constraints
    poll_question_max_len: int = 300
    poll_option_max_len: int = 100
    poll_explanation_max_len: int = 200
    poll_max_options: int = 10
    poll_min_open_period: int = 5
    poll_max_open_period: int = 600


def load_config() -> Config:
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    if not bot_token or bot_token == "YOUR_TELEGRAM_BOT_TOKEN_HERE":
        raise RuntimeError(
            "BOT_TOKEN topilmadi! .env faylini yarating (.env.example asosida) "
            "va Telegram @BotFather dan olgan tokenni kiriting."
        )

    max_mb = int(os.getenv("MAX_FILE_SIZE_MB", "10"))
    max_questions = int(os.getenv("MAX_QUESTIONS_PER_FILE", "800"))

    return Config(
        bot_token=bot_token,
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
        max_file_size_mb=max_mb,
        max_file_size_bytes=max_mb * 1024 * 1024,
        max_questions_per_file=max_questions,
        db_path=os.getenv("DB_PATH", "data/quiz_bot.db").strip() or "data/quiz_bot.db",
        database_url=os.getenv("DATABASE_URL", "").strip(),
    )
