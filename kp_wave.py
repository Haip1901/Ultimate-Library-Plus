"""kp_wave - compute the RGB waveform from audio (ffmpeg decoding + numpy, no Qt), cached on disk, in the background.

Red = bass, green = mid, blue = treble. Waveform data: uint8 array (columns, 4) = peak, bass, mid, treble.
"""
import hashlib
import os
import shutil
import subprocess
import threading
import time
import traceback
import unicodedata

import kp_core as K


class _LazyNumpy:
    """Import numpy only when really needed (background thread) so the app starts faster."""

    def __getattr__(self, name):
        global np
        import numpy
        np = numpy
        return getattr(numpy, name)


np = _LazyNumpy()

VERSION = 2            # bump this when the computation changes, to discard old caches
FRAME = 1024           # samples per FFT frame
COLUMNS = 2000         # columns stored per track
RATE = 22050           # ffmpeg output sample rate (mono) - enough for 3 bands, lighter than 44.1k
CHUNK = 256 * 1024     # bytes per read (~6 s of audio)
PARTIAL_EVERY = 0.25   # seconds between partial waveform updates
BASS_HZ = 200.0
TREBLE_HZ = 2500.0


def to_mono(raw, kind, channels):
    """PCM bytes -> float32 mono [-1, 1]. kind: u8 | i16 | i32 | f32."""
    dtype, offset, scale = {"u8": (np.uint8, 128.0, 128.0), "i16": (np.int16, 0.0, 32768.0),
                            "i32": (np.int32, 0.0, 2147483648.0), "f32": (np.float32, 0.0, 1.0)}[kind]
    channels = max(1, int(channels))
    a = np.frombuffer(raw, dtype=dtype, count=len(raw) // np.dtype(dtype).itemsize)
    a = a[:len(a) // channels * channels].astype(np.float32)
    if offset:
        a -= offset
    if scale != 1.0:
        a /= scale
    if channels > 1:
        a = a.reshape(-1, channels).mean(axis=1)
    return np.nan_to_num(a, copy=False)


class WaveBuilder:
    """Receives audio in chunks (feed), returns the waveform at the end (result)."""

    def __init__(self):
        self.rate = 0
        self.rest = np.zeros(0, np.float32)
        self.frames = []
        self.window = np.hanning(FRAME).astype(np.float32)
        self.bands = None

    def feed(self, mono, rate):
        if not self.rate:
            if rate <= 0:
                return
            self.rate = rate
            f = np.fft.rfftfreq(FRAME, 1.0 / rate)
            self.bands = ((f >= 20) & (f < BASS_HZ), (f >= BASS_HZ) & (f < TREBLE_HZ), f >= TREBLE_HZ)
        a = np.concatenate((self.rest, mono)) if len(self.rest) else mono
        n = len(a) // FRAME
        self.rest = a[n * FRAME:].copy()
        if not n:
            return
        x = a[:n * FRAME].reshape(n, FRAME)
        power = np.abs(np.fft.rfft(x * self.window, axis=1)) ** 2
        cols = [np.abs(x).max(axis=1)] + [np.sqrt(power[:, m].sum(axis=1)) for m in self.bands]
        self.frames.append(np.stack(cols, axis=1).astype(np.float32))

    def result(self, columns=COLUMNS, final=True):
        """uint8 (n, 4) or None if there is no data. final=False: preview, feeding can continue."""
        if final and len(self.rest) and self.rate:
            self.feed(np.zeros(FRAME - len(self.rest), np.float32), self.rate)
        if not self.frames:
            return None
        a = np.concatenate(self.frames)
        n = min(columns, len(a))
        edges = np.arange(n) * len(a) // n
        size = np.diff(np.append(edges, len(a)))[:, None]
        peak = np.maximum.reduceat(a[:, 0], edges)
        band = np.add.reduceat(a[:, 1:], edges, axis=0) / size
        # each band is normalized to its own peak (otherwise bass dominates and the waveform is all red)
        ref = np.percentile(band, 98, axis=0)
        ref = np.maximum(ref, max(float(ref.max()) * 0.08, 1e-6))
        out = np.empty((n, 4), np.float32)
        out[:, 0] = peak / max(float(peak.max()), 1e-6)
        out[:, 1:] = band / ref
        return (np.clip(out, 0.0, 1.0) * 255 + 0.5).astype(np.uint8)


def preload():
    """Import numpy ahead in a background thread: the first playback does not stall on the import."""
    np.fft.rfft(np.zeros(FRAME, np.float32))


def render(data, width, height):
    """Render the waveform to a BGRA uint8 image (height, width, 4), transparent background (for QImage ARGB32)."""
    width, height = max(1, int(width)), max(1, int(height))
    n = len(data)
    if n >= width:   # downscaling: take the max of merged columns
        d = np.maximum.reduceat(data, np.arange(width) * n // width, axis=0)
    else:
        d = data[np.arange(width) * n // width]
    d = d.astype(np.float32) / 255.0
    rgb = d[:, 1:] ** 1.8
    rgb /= np.maximum(rgb.max(axis=1, keepdims=True), 1e-6)
    rgb = (35 + 220 * rgb).astype(np.uint8)
    half = np.maximum(d[:, 0] * (height / 2.0 - 1), 0.5)
    y = np.abs(np.arange(height, dtype=np.float32) + 0.5 - height / 2.0)[:, None]
    img = np.zeros((height, width, 4), np.uint8)
    img[..., :3] = rgb[None, :, ::-1]
    img[..., 3] = np.where(y <= half[None, :], 255, 0)
    return img


# ---------------------------------------------------------------- files / cache
def resolve_path(path):
    """Actual path on disk (XML paths are NFC-normalized, file names on disk may be NFD). None if absent."""
    if os.path.isfile(path):
        return path
    folder, name = os.path.split(path)
    want = unicodedata.normalize("NFC", name).lower()
    try:
        for f in os.listdir(folder or "."):
            if unicodedata.normalize("NFC", f).lower() == want:
                return os.path.join(folder, f)
    except OSError:
        pass
    return None


def cache_dir():
    return os.path.join(os.path.dirname(K.settings_path()), "wave")


def cache_file(path):
    st = os.stat(path)
    key = f"{VERSION}|{os.path.normcase(os.path.abspath(path))}|{st.st_size}|{st.st_mtime_ns}"
    return os.path.join(cache_dir(), hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest() + ".npy")


def load_cache(path):
    try:
        d = np.load(cache_file(path), allow_pickle=False)
        if d.dtype == np.uint8 and d.ndim == 2 and d.shape[1] == 4 and len(d):
            return d
    except Exception:
        pass
    return None


def save_cache(path, data):
    try:
        p = cache_file(path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "wb") as f:
            np.save(f, data, allow_pickle=False)
        os.replace(p + ".tmp", p)
    except Exception:
        pass


# ---------------------------------------------------------------- decode / background
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_ffmpeg():
    """ffmpeg bundled with imageio-ffmpeg, otherwise searched in PATH. None if not found."""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def open_decoder(path):
    exe = find_ffmpeg()
    if not exe:
        raise RuntimeError("ffmpeg not found")
    return subprocess.Popen(
        [exe, "-v", "quiet", "-nostdin", "-i", path, "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(RATE),
         "-f", "s16le", "pipe:1"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)


class WaveService:
    """One background thread: computes the waveform of the selected track, then precomputes the next ones.
    on_data(token, waveform | None, decoded_seconds, done) is called FROM THE BACKGROUND THREAD."""

    def __init__(self, on_data):
        self.on_data = on_data
        self._cv = threading.Condition()
        self._job = None
        self._stop = threading.Event()
        self._proc = None
        self._busy = False
        self._closed = False
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def request(self, token, path, ahead=(), track=None):
        """track: the track the player is loading into RAM (kp_audio.Track) -> compute from it, no second decode."""
        with self._cv:
            self._abort()
            self._job = (token, path, tuple(ahead), track)
            self._cv.notify_all()

    def cancel(self):
        """Cancel everything and wait for ffmpeg to exit (releases files)."""
        with self._cv:
            self._job = None
            self._abort()
            self._cv.wait_for(lambda: not self._busy, timeout=5)

    def close(self):
        self.cancel()
        with self._cv:
            self._closed = True
            self._cv.notify_all()
        self._thread.join(timeout=5)

    def _abort(self):
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.kill()
            except OSError:
                pass

    def _loop(self):
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._closed or self._job is not None)
                if self._closed:
                    return
                token, path, ahead, track = self._job
                self._job = None
                stop = self._stop = threading.Event()
                self._busy = True
            try:
                if track is None:
                    self._build(path, stop, token)
                else:
                    self._build_ram(track, path, stop, token)
                for p in ahead:
                    if stop.is_set():
                        break
                    real = resolve_path(p)
                    if real:
                        self._build(real, stop, None)
            except Exception:
                traceback.print_exc()
            finally:
                with self._cv:
                    self._busy = False
                    self._cv.notify_all()

    def _send(self, stop, token, *args):
        if token is not None and not stop.is_set():
            self.on_data(token, *args)

    def _build_ram(self, track, path, stop, token):
        """Compute the waveform from 16-bit stereo PCM being loaded in RAM."""
        data = load_cache(path)
        if data is not None:
            self._send(stop, token, data, 0.0, True)
            return
        try:
            half = track.rate // 2          # merge 2 frames into 1: enough for 3 bands, twice as light
            step = track.rate * 4 * 4       # at most 4 seconds per step
            off, last = 0, time.monotonic()
            builder = WaveBuilder()
            while not stop.is_set():
                done = track.done           # read size BEFORE, so the last part is not missed
                end = min(track.size, off + step)
                end -= (end - off) % 8
                if end > off:
                    with track.lock:
                        raw = bytes(track.buf[off:end])
                    pcm = np.frombuffer(raw, np.int16).astype(np.float32)
                    builder.feed(pcm.reshape(-1, 4).mean(axis=1) / 32768.0, half)
                    off = end
                    if token is not None and time.monotonic() - last >= PARTIAL_EVERY:
                        part = builder.result(final=False)
                        if part is not None:
                            self._send(stop, token, part, off / (track.rate * 4), False)
                        last = time.monotonic()
                    time.sleep(0.002)       # yield to the UI and the audio thread
                elif done:
                    break
                else:
                    stop.wait(0.03)
            if stop.is_set() or track.aborted:
                return
            if track.cut:                   # track too long, RAM only holds the first part: decode separately for the whole
                self._build(path, stop, token)
                return
            data = builder.result()
            if track.ok and data is not None:
                save_cache(path, data)
            self._send(stop, token, data, off / (track.rate * 4), True)
        except Exception:
            traceback.print_exc()
            self._send(stop, token, None, 0.0, True)

    def _build(self, path, stop, token):
        """token=None: only precompute into the cache."""
        data = load_cache(path)
        if data is not None:
            self._send(stop, token, data, 0.0, True)
            return
        proc = None
        try:
            with self._cv:
                if stop.is_set():
                    return
                proc = self._proc = open_decoder(path)
            builder, total, last, odd = WaveBuilder(), 0, time.monotonic(), b""
            while not stop.is_set():
                raw = proc.stdout.read(CHUNK)
                if not raw:
                    break
                raw = odd + raw
                even = len(raw) // 2 * 2
                raw, odd = raw[:even], raw[even:]
                builder.feed(to_mono(raw, "i16", 1), RATE)
                total += len(raw) // 2
                if token is not None and time.monotonic() - last >= PARTIAL_EVERY:
                    part = builder.result(final=False)
                    if part is not None:
                        self._send(stop, token, part, total / RATE, False)
                    last = time.monotonic()
            if stop.is_set():
                return
            ok = proc.wait(timeout=10) == 0
            data = builder.result()
            if ok and data is not None:  # do not cache if the file failed midway
                save_cache(path, data)
            self._send(stop, token, data, total / RATE, True)
        except Exception:
            traceback.print_exc()
            self._send(stop, token, None, 0.0, True)
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                proc.stdout.close()
                proc.wait()
            self._proc = None
