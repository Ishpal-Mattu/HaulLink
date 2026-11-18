"""Where Alembic (migrations/env.py) finds the database. Reads .env if there is one."""
import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# A real environment variable wins over .env (load_dotenv never overrides).
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg://haullink:haullink@localhost:5432/haullink")
