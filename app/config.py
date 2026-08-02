import os
from dotenv import load_dotenv

# .env is the source of truth — override any vars already exported in the
# shell so a stale placeholder can't shadow real credentials.
load_dotenv(override=True)

class Settings:
    DATABASE_URL: str = os.getenv("DATABASE_URL")
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN")
    GROQ_API_KEY: str | None = os.getenv("GROQ_API_KEY")
    # Comma-separated Telegram user ids allowed to use the bot (single-user MVP).
    ALLOWED_CHAT_IDS: list[int] = [
        int(x.strip()) for x in os.getenv("ALLOWED_CHAT_IDS", "").split(",") if x.strip()
    ]

settings = Settings()
