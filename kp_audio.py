"""kp_audio - load a whole track into RAM and supply PCM to the audio stream. No Qt.

Track  : one thread decodes with ffmpeg -> 16-bit stereo PCM in RAM (playable while still loading).
Engine : playback position. read(n) always returns exactly n bytes (padded with silence), so the output
         never has to close / reopen on seek or pause -> Bluetooth headsets do not restart.
"""
import subprocess
import threading

import kp_wave as W

FRAME = 4                    # bytes per frame: 2 channels x 16 bit
CHUNK = 64 * 1024
MAX_SECONDS = 30 * 60        # RAM cap (~350 MB at 48 kHz); longer tracks only load the first part
FADE_FRAMES = 240            # ~5 ms fade-in after a seek, avoids clicks


def _length(path):
    """Duration in seconds from tags, 0 if unreadable (only for display while loading)."""
    try:
        import mutagen
        return float(mutagen.File(path).info.length)
    except Exception:
        return 0.0


class Track:
    def __init__(self, path, rate, max_seconds=MAX_SECONDS):
        self.path, self.rate = path, rate
        self.limit = int(max_seconds * rate) * FRAME
        self.buf = bytearray()
        self.size = 0            # bytes decoded so far
        self.seconds = 0.0
        self.done = self.cut = False
        self.ok = False          # whole track decoded cleanly (only then is the waveform cached)
        self.error = ""
        self.lock = threading.Lock()
        self._stop = False       # True: this track was abandoned
        self._proc = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            self.seconds = _length(self.path)
            if self.seconds > 0:  # preallocate once to avoid repeated growth
                self.buf = bytearray(min(self.limit, int((self.seconds + 1) * self.rate) * FRAME))
            exe = W.find_ffmpeg()
            if not exe:
                raise RuntimeError("ffmpeg not found")
            if self._stop:
                return
            self._proc = subprocess.Popen(
                [exe, "-v", "quiet", "-nostdin", "-i", self.path, "-vn", "-sn", "-dn", "-ac", "2",
                 "-ar", str(self.rate), "-f", "s16le", "pipe:1"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=W._NO_WINDOW)
            while not self._stop:
                raw = self._proc.stdout.read(CHUNK)  # reads a full CHUNK, short only at the end
                if not raw:
                    break
                room = self.limit - self.size
                if len(raw) > room:
                    raw, self.cut = raw[:room], True
                with self.lock:
                    self.buf[self.size:self.size + len(raw)] = raw
                    self.size += len(raw)
                if self.cut:
                    break
            if not self._stop and not self.cut:
                self.ok = self._proc.wait(timeout=10) == 0 and self.size > 0
                if not self.ok and not self.size:
                    self.error = "ffmpeg cannot decode this file"
        except Exception as e:  # including MemoryError
            self.error = f"{type(e).__name__}: {e}"
        finally:
            proc = self._proc
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                proc.stdout.close()
                proc.wait()
            self.size -= self.size % FRAME
            self.done = True

    @property
    def aborted(self):
        return self._stop

    def stop(self):
        """Ask decoding to stop, do NOT wait (switching tracks must not freeze the UI)."""
        self._stop = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def close(self):
        """Stop and wait for ffmpeg to exit (releases the file)."""
        self.stop()
        self.thread.join(timeout=5)


class Engine:
    """Called from 2 threads: GUI (load / play / seek) and audio thread (read)."""

    def __init__(self, rate=48000):
        self.rate = rate
        self.track = None
        self.pos = 0             # next byte to output
        self.floor = 0           # last play / seek point
        self.queued = 0          # bytes still in the device buffer (updated by the audio thread)
        self._playing = False
        self._fade = False
        self._retired = []       # abandoned tracks whose threads may still be running
        self.lock = threading.RLock()

    def load(self, path):
        """path None: drop the loading track and wait for every ffmpeg to exit (release files before rename / move)."""
        with self.lock:
            old, self.track = self.track, None
            self.pos = self.floor = 0
            self._playing = False
        if old is not None:
            old.stop()
            self._retired.append(old)
        if not path:
            for t in self._retired:
                t.close()
        self._retired = [t for t in self._retired if t.thread.is_alive()]
        if path:
            track = Track(path, self.rate)
            with self.lock:
                self.track = track

    def loaded(self):
        return self.track is not None

    def playing(self):
        return self._playing

    def error(self):
        return self.track.error if self.track else ""

    def _bytes(self, ms):
        return int(ms * self.rate / 1000) * FRAME

    def _ms(self, n):
        return int(n // FRAME * 1000 / self.rate)

    def duration(self):
        """ms. Loading: from tags (or the loaded part); done: the actual decoded length."""
        t = self.track
        if t is None:
            return 0
        got = self._ms(t.size)
        if t.done:
            return got
        return max(got, min(int(t.seconds * 1000), self._ms(t.limit)))

    def position(self):
        """ms currently audible (minus what is still in the device buffer)."""
        with self.lock:
            n = self.pos
            if self._playing:
                n = max(self.floor, n - self.queued)
            return self._ms(n)

    def play(self):
        with self.lock:
            t = self.track
            if t is None:
                return
            if t.done and self.pos >= t.size:  # end of track: play from the start
                self.pos = 0
            if not self._playing:
                self.floor, self._fade, self._playing = self.pos, True, True

    def pause(self):
        with self.lock:
            self._playing = False

    def seek(self, ms):
        with self.lock:
            if self.track is None:
                return
            n = max(0, self._bytes(ms))
            if self.track.done:
                n = min(n, self.track.size)
            self.pos = self.floor = min(n, self.track.limit)
            self._fade = True

    def read(self, n):
        out = bytearray(n)
        with self.lock:
            t = self.track
            if not self._playing or t is None:
                return bytes(out)
            with t.lock:
                k = max(0, min(n, t.size - self.pos))
                k -= k % FRAME
                if k:
                    out[:k] = t.buf[self.pos:self.pos + k]
            if k:
                if self._fade:
                    _fade_in(out, k)
                    self._fade = False
                self.pos += k
            if k < n and t.done and self.pos >= t.size - t.size % FRAME:
                self._playing = False
        return bytes(out)

    def unread(self, n):
        """The device accepted only part: step back so no audio is lost."""
        with self.lock:
            if self._playing:
                self.pos = max(self.floor, self.pos - n)


def _fade_in(out, k):
    import numpy as np
    frames = min(k // FRAME, FADE_FRAMES)
    a = np.frombuffer(out, np.int16, frames * 2)
    ramp = np.repeat(np.linspace(0.0, 1.0, frames, endpoint=False), 2)
    a[:] = (a * ramp).astype(np.int16)
