"""Image-build check: faster-whisper 1.x passes metadata_errors to av.open."""
import av

try:
    av.open("/nonexistent.webm", metadata_errors="ignore")
except TypeError:
    raise SystemExit("PyAV is incompatible with faster-whisper: pin av in requirements-gpu.txt")
except Exception:
    pass
print("PyAV", av.__version__, "accepts metadata_errors")
