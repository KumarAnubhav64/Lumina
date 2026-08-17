from sqlalchemy import create_engine, pool
from sqlalchemy.orm import sessionmaker
from app.config import settings

# NullPool: open a connection per session and close it when the session ends,
# so no idle connection lingers and keeps the Neon compute from scaling to
# zero between bot messages. All call sites use short-lived
# `with SessionLocal() as db:` blocks, so this is a safe swap.
engine = create_engine(
    settings.DATABASE_URL,
    echo=False,
    poolclass=pool.NullPool,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)
