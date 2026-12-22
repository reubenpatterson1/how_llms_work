"""Gunicorn entry point: ask_service.wsgi:app"""
import logging
import threading

from .app import Deps, create_app
from .config import Settings, from_env
from .gemma import GemmaClient
from .invites import InviteStore
from .limits import Limiter
from .logdb import LogDB
from .runtime import load_runtime
from .stt import OffTranscriber, WhisperTranscriber
from .video import build_video
from .voice import build_voice


def build_deps(settings: Settings) -> Deps:
    data = settings.data_dir
    key_file = data / "service.key"
    if not key_file.is_file():
        raise RuntimeError("service.key is missing from the data folder")
    key = key_file.read_text().strip()
    if len(key) < 32:
        raise RuntimeError("service.key must be at least 32 characters")
    runtime = load_runtime(settings)
    if settings.stt == "off":
        transcriber = OffTranscriber()
    else:
        transcriber = WhisperTranscriber(download_root=data / "models")
    gemma = GemmaClient(settings.gemma_url, settings.gemma_model)
    logdb = LogDB(data / "log.sqlite3")
    voice = build_voice(settings, runtime, gemma, logdb)
    video = build_video(settings, voice, logdb)
    return Deps(settings=settings, runtime=runtime, invites=InviteStore(data / "invites.tsv"),
                limiter=Limiter(), gemma=gemma, transcriber=transcriber, logdb=logdb, key=key,
                voice=voice, video=video)


logging.basicConfig(level=logging.INFO)
_deps = build_deps(from_env())
app = create_app(_deps)
# Never run gunicorn with --preload: the voice pool and render threads would not survive the fork.
if _deps.voice is not None:
    _deps.voice.start()
if _deps.video is not None:
    _deps.video.start()
threading.Thread(target=_deps.transcriber.warm, daemon=True).start()
