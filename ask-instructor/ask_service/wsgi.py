"""Gunicorn entry point: ask_service.wsgi:app"""
import logging
import threading

from .app import Deps, create_app
from .config import Settings, from_env
from .gemma import GemmaClient
from .invites import InviteStore
from .limits import Limiter
from .logdb import LogDB
from .packs import load_packs
from .prompt import system_text
from .stt import OffTranscriber, WhisperTranscriber


def build_deps(settings: Settings) -> Deps:
    data = settings.data_dir
    rules_file = data / "rules.txt"
    key_file = data / "service.key"
    if not rules_file.is_file():
        raise RuntimeError("rules.txt is missing from the data folder")
    if not key_file.is_file():
        raise RuntimeError("service.key is missing from the data folder")
    key = key_file.read_text().strip()
    if len(key) < 32:
        raise RuntimeError("service.key must be at least 32 characters")
    rules = rules_file.read_text()
    canaries_file = data / "canaries.txt"
    canaries = ()
    if canaries_file.is_file():
        canaries = tuple(line.strip() for line in canaries_file.read_text().splitlines() if line.strip())
    if not canaries:
        logging.getLogger("ask_service").warning(
            "canaries.txt is missing or empty: the rules-leak check is OFF")
    packs = load_packs(data / "packs")
    if settings.stt == "off":
        transcriber = OffTranscriber()
    else:
        transcriber = WhisperTranscriber(download_root=data / "models")
    return Deps(settings=settings, packs=packs,
                systems={module: system_text(rules, pack) for module, pack in packs.items()},
                canaries=canaries, invites=InviteStore(data / "invites.tsv"), limiter=Limiter(),
                gemma=GemmaClient(settings.gemma_url, settings.gemma_model), transcriber=transcriber,
                logdb=LogDB(data / "log.sqlite3"), key=key)


_deps = build_deps(from_env())
app = create_app(_deps)
threading.Thread(target=_deps.transcriber.warm, daemon=True).start()
