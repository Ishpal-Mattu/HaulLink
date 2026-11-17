import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str
    jwt_ttl_seconds: int = 1800
    commission_bps: int = 1250
    hold_ttl_seconds: int = 120
    sweep_interval_seconds: int = 30

    @staticmethod
    def from_env() -> "Settings":
        return Settings(
            database_url=os.environ["DATABASE_URL"],
            jwt_secret=os.environ["JWT_SECRET"],          # >= 32 chars, never commit it
            jwt_ttl_seconds=int(os.getenv("JWT_TTL_SECONDS", "1800")), # how long a JWT is valid for (in seconds)
            commission_bps=int(os.getenv("COMMISSION_BPS", "1250")), # 12.5% in basis points (percentage / 0.01)
            hold_ttl_seconds=int(os.getenv("HOLD_TTL_SECONDS", "120")), # how long a load can be held before it is automatically reopened
            sweep_interval_seconds=int(os.getenv("SWEEP_INTERVAL_SECONDS", "30")), # how often the sweeper runs to check if any loads are stuck on hold and need to be reopened
        )
