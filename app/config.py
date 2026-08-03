import os
import secrets

from dotenv import load_dotenv

# .env is the source of truth — override any vars already exported in the
# shell so a stale placeholder can't shadow real credentials.
load_dotenv(override=True)

class Settings:
    DATABASE_URL: str = os.getenv("DATABASE_URL")
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN")
    GROQ_API_KEY: str | None = os.getenv("GROQ_API_KEY")
    # Wall clock for triggers/status/plans. Render containers run in UTC
    # regardless of region — everything user-facing goes through app.time
    # so nudges fire at YOUR time, not the server's. IANA name, e.g.
    # Asia/Kolkata (IST), UTC, America/Los_Angeles.
    TIMEZONE: str = os.getenv("TIMEZONE") or "Asia/Kolkata"
    # Multimodal model used to extract a timetable from a photo (/scan).
    GROQ_VISION_MODEL: str = os.getenv("GROQ_VISION_MODEL") or "qwen/qwen3.6-27b"
    # Comma-separated Telegram user ids allowed to use the bot (single-user MVP).
    ALLOWED_CHAT_IDS: list[int] = [
        int(x.strip()) for x in os.getenv("ALLOWED_CHAT_IDS", "").split(",") if x.strip()
    ]
    # Deployment (Render free tier, webhook mode — see README "Deploy").
    # When PUBLIC_WEBHOOK_URL is set, the FastAPI lifespan points Telegram's
    # webhook here (inbound pushes keep the free instance awake). Unset →
    # the API runs botless and polling stays for local dev.
    PUBLIC_WEBHOOK_URL: str | None = os.getenv("PUBLIC_WEBHOOK_URL")
    WEBHOOK_PATH: str = os.getenv("WEBHOOK_PATH") or "/webhook"
    # Random per-process if unset — set it in Render for stability across restarts.
    WEBHOOK_SECRET: str = os.getenv("WEBHOOK_SECRET") or secrets.token_hex(16)

settings = Settings()
