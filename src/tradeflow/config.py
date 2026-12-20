"""Runtime configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("TRADEFLOW_DATABASE_URL", "sqlite:///./tradeflow.db")
    fix_sender_comp_id: str = os.getenv("TRADEFLOW_FIX_SENDER", "TRADEFLOW")
    fix_target_comp_id: str = os.getenv("TRADEFLOW_FIX_TARGET", "CPTYGW")
    fat_finger_tolerance: float = float(os.getenv("TRADEFLOW_FAT_FINGER_TOLERANCE", "0.10"))
    default_user: str = os.getenv("TRADEFLOW_USER", "system")


settings = Settings()
