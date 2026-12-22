"""One-encoder ffmpeg muxer producing fragmented MP4, plus a test double."""
import os
import queue
import subprocess
import threading

from video_service.framing import Fmp4Splitter


def mux_argv(fps, width, height, audio_rate, audio_fd, ffmpeg="ffmpeg"):
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps),
        "-thread_queue_size", "512", "-i", "pipe:0",
        "-f", "s16le", "-ar", str(audio_rate), "-ac", "1",
        "-thread_queue_size", "512", "-i", f"pipe:{audio_fd}",
        "-map", "0:v", "-map", "1:a",
        "-vf", "scale=512:512:flags=bicubic,setsar=1",
        "-c:v", "libx264", "-profile:v", "main", "-level:v", "3.1", "-pix_fmt", "yuv420p",
        "-preset", "veryfast", "-tune", "zerolatency",
        "-b:v", "700k", "-maxrate", "700k", "-bufsize", "700k",
        "-g", str(fps), "-keyint_min", str(fps), "-sc_threshold", "0",
        "-force_key_frames", "expr:gte(t,n_forced*1)",
        "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-ar", "48000",
        "-movflags", "empty_moov+default_base_moof+frag_keyframe",
        "-flush_packets", "1", "-f", "mp4", "pipe:1",
    ]


class MuxError(Exception):
    pass


def _writer(q, sink):
    """Drain q into sink (a file object); None is the end sentinel."""
    try:
        while True:
            item = q.get()
            if item is None:
                break
            sink.write(item)
            sink.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            sink.close()
        except (BrokenPipeError, OSError):
            pass


class Muxer:
    def __init__(self, fps, width, height, audio_rate, popen=subprocess.Popen, ffmpeg="ffmpeg"):
        r, w = os.pipe()
        try:
            self._proc = popen(
                mux_argv(fps, width, height, audio_rate, r, ffmpeg=ffmpeg),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, pass_fds=(r,),
            )
        finally:
            os.close(r)
        self._vq = queue.Queue()
        self._aq = queue.Queue()
        self._wfile = os.fdopen(w, "wb")
        self._threads = [
            threading.Thread(target=_writer, args=(self._vq, self._proc.stdin), daemon=True),
            threading.Thread(target=_writer, args=(self._aq, self._wfile), daemon=True),
        ]
        for t in self._threads:
            t.start()
        self._aborted = False

    def video(self, frames):
        self._vq.put(frames)

    def audio(self, pcm):
        self._aq.put(pcm)

    def close(self):
        self._vq.put(None)
        self._aq.put(None)

    def fragments(self):
        splitter = Fmp4Splitter()
        stdout = self._proc.stdout
        read = getattr(stdout, "read1", stdout.read)
        while True:
            data = read(65536)
            if not data:
                break
            try:
                parts = splitter.feed(data)
            except ValueError as e:
                raise MuxError(f"bad fmp4 from ffmpeg: {e}")
            for part in parts:
                yield part
        code = self._proc.wait()
        if code != 0 and not self._aborted:
            raise MuxError(f"ffmpeg exit {code}")

    def abort(self):
        if self._aborted:
            return
        self._aborted = True
        try:
            self._proc.kill()
        except OSError:
            pass
        self._vq.put(None)
        self._aq.put(None)
        for f in (self._proc.stdin, self._wfile, self._proc.stdout):
            try:
                f.close()
            except (BrokenPipeError, OSError, ValueError):
                pass
        try:
            self._proc.wait(timeout=2)
        except Exception:
            pass


class FakeMuxer:
    """Test double: INIT, then one FRAG per fps video frames, remainder at close."""

    def __init__(self, fps, width, height, audio_rate=24000, popen=None, ffmpeg="ffmpeg"):
        self._fps = fps
        self._frame_size = width * height * 3
        self._pending = 0
        self._q = queue.Queue()
        self.video_frames = 0
        self.audio_bytes = 0
        self.aborted = False

    def video(self, frames):
        n = len(frames) // self._frame_size
        self.video_frames += n
        self._pending += n
        while self._pending >= self._fps:
            self._pending -= self._fps
            self._q.put(b"FRAG")

    def audio(self, pcm):
        self.audio_bytes += len(pcm)

    def close(self):
        if self._pending:
            self._pending = 0
            self._q.put(b"FRAG")
        self._q.put(None)

    def fragments(self):
        yield b"INIT"
        while True:
            item = self._q.get()
            if item is None:
                return
            yield item

    def abort(self):
        self.aborted = True
        self._q.put(None)
