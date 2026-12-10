import io
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

log = logging.getLogger("ask_service")

MAX_SECONDS = 35.0
SAMPLE_RATE = 16000


class NoSpeech(Exception):
    pass


class TooLong(Exception):
    pass


class SttError(Exception):
    pass


@dataclass(frozen=True)
class Heard:
    text: str
    audio_seconds: float


def glossary(terms: Sequence[str], max_chars: int = 900) -> str:
    kept = []
    for term in terms:
        if len("Glossary: " + ", ".join(kept + [term]) + ".") > max_chars:
            break
        kept.append(term)
    return "Glossary: " + ", ".join(kept) + "." if kept else ""


class WhisperTranscriber:
    def __init__(self, model_name: str = "large-v3-turbo", device: str = "cuda",
                 compute_type: str = "float16", download_root: Path | None = None):
        self.model_name = model_name
        self.device = device
        self.compute_type = compute_type
        self.download_root = download_root
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        # caller holds the lock
        if self._model is None:
            import faster_whisper
            self._model = faster_whisper.WhisperModel(
                self.model_name,
                device=self.device,
                compute_type=self.compute_type,
                download_root=str(self.download_root) if self.download_root else None,
            )
        return self._model

    def warm(self) -> None:
        with self._lock:
            try:
                self._load()
            except Exception:
                log.exception("speech model failed to load")

    def transcribe(self, audio: bytes, terms: Sequence[str]) -> Heard:
        try:
            import faster_whisper
            samples = faster_whisper.decode_audio(io.BytesIO(audio), sampling_rate=SAMPLE_RATE)
        except Exception as e:
            raise SttError("could not decode audio") from e
        audio_seconds = len(samples) / SAMPLE_RATE
        if audio_seconds > MAX_SECONDS:
            raise TooLong(f"{audio_seconds:.1f}s of audio")
        with self._lock:
            try:
                model = self._load()
            except Exception as e:
                raise SttError("could not load the speech model") from e
            try:
                segments, _info = model.transcribe(
                    samples,
                    language="en",
                    vad_filter=True,
                    beam_size=5,
                    condition_on_previous_text=False,
                    initial_prompt=glossary(terms) or None,
                )
                text = " ".join(s.text.strip() for s in segments).strip()
            except Exception as e:
                raise SttError("transcription failed") from e
        if not text:
            raise NoSpeech()
        return Heard(text, audio_seconds)


class OffTranscriber:
    def warm(self) -> None:
        pass

    def transcribe(self, audio: bytes, terms: Sequence[str]) -> Heard:
        raise SttError("speech to text is off")
