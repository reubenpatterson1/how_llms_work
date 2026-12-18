import logging
import os

from .app import build

logging.basicConfig(level=logging.INFO)
app = build(os.environ)
