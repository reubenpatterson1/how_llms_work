from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    gemma_url: str
    gemma_model: str
    widget_version: str
    second_image: bool
    stt: str
    router: bool = True
    router_timeout: float = 3.0
    general: bool = True
    context_tokens: int = 32768
    chars_per_token: float = 3.2
    image_tokens: int = 1600
    voice: str = "0"
    voice_url: str = ""
    voice_judge: bool = False
    video: str = "0"
    video_url: str = ""


def _flag(env: Mapping[str, str], name: str) -> bool:
    value = env.get(name, "1")
    if value not in ("0", "1"):
        raise ValueError(f"{name} must be 0 or 1, got {value!r}")
    return value == "1"


def from_env(env: Mapping[str, str] = os.environ) -> Settings:
    router_timeout = float(env.get("ASK_ROUTER_TIMEOUT", "3.0"))
    if not (math.isfinite(router_timeout) and router_timeout > 0):
        raise ValueError("ASK_ROUTER_TIMEOUT must be > 0")
    voice = env.get("ASK_VOICE", "0")
    if voice not in ("0", "owner", "1"):
        log.warning("ASK_VOICE invalid value; voice is off")
        voice = "0"
    video = env.get("ASK_VIDEO", "0")
    if video not in ("0", "owner", "1"):
        log.warning("ASK_VIDEO invalid value; video is off")
        video = "0"
    voice_judge = env.get("ASK_VOICE_JUDGE", "0")
    if voice_judge not in ("0", "1"):
        raise ValueError(f"ASK_VOICE_JUDGE must be 0 or 1, got {voice_judge!r}")
    return Settings(
        data_dir=Path(env.get("ASK_DATA_DIR", "/data")),
        gemma_url=env.get("ASK_GEMMA_URL", "http://127.0.0.1:8000/v1"),
        gemma_model=env.get("ASK_GEMMA_MODEL", "gemma4"),
        widget_version=env.get("ASK_WIDGET_VERSION", "1"),
        second_image=env.get("ASK_SECOND_IMAGE", "1") != "0",
        stt=env.get("ASK_STT", "whisper"),
        router=_flag(env, "ASK_ROUTER"),
        router_timeout=router_timeout,
        general=_flag(env, "ASK_GENERAL"),
        context_tokens=int(env.get("ASK_CONTEXT_TOKENS", "32768")),
        chars_per_token=float(env.get("ASK_CHARS_PER_TOKEN", "3.2")),
        image_tokens=int(env.get("ASK_IMAGE_TOKENS", "1600")),
        voice=voice,
        voice_url=env.get("ASK_VOICE_URL", "").strip(),
        voice_judge=voice_judge == "1",
        video=video,
        video_url=env.get("ASK_VIDEO_URL", "").strip(),
    )
