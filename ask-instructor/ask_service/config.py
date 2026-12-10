from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    gemma_url: str
    gemma_model: str
    widget_version: str
    second_image: bool
    stt: str


def from_env(env: Mapping[str, str] = os.environ) -> Settings:
    return Settings(
        data_dir=Path(env.get("ASK_DATA_DIR", "/data")),
        gemma_url=env.get("ASK_GEMMA_URL", "http://127.0.0.1:8000/v1"),
        gemma_model=env.get("ASK_GEMMA_MODEL", "gemma4"),
        widget_version=env.get("ASK_WIDGET_VERSION", "1"),
        second_image=env.get("ASK_SECOND_IMAGE", "1") != "0",
        stt=env.get("ASK_STT", "whisper"),
    )
