"""WSGI entry point. gunicorn must never run with --preload: the render processes and
their GPU state must be created in the serving worker, not inherited from a master."""
import logging
import os

from video_service.app import build

logging.basicConfig(level=logging.INFO)

app = build(os.environ)
