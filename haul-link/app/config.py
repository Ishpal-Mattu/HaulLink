import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    database_url: str
    commission_bps: int = 1250       # 12.5% in basis points (1 bp = 0.01%)
    cookie_secure: bool = False      # true only when the site runs on https://
    stripe_secret_key: Optional[str] = None

    @staticmethod
    def from_env() -> "Settings":
        return Settings(
            database_url=os.environ["DATABASE_URL"],
            commission_bps=int(os.getenv("COMMISSION_BPS", "1250")),
            cookie_secure=os.getenv("COOKIE_SECURE", "false").lower() == "true",
            stripe_secret_key=os.getenv("STRIPE_SECRET_KEY"),
        )


# Read once when the app starts. Everyone imports this same object.
settings = Settings.from_env()
