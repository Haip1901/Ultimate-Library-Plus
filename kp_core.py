"""kp_core - processing logic of Ultimate Library Plus (independent of the UI).

Read Camelot keys from rekordbox.xml / tags, write "5A - " into Title, strip accents, embed covers.
"""
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from array import array
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache

from mutagen import File as MFile
from mutagen.aiff import AIFF
from mutagen.id3 import APIC, ID3, ID3NoHeaderError, TIT2
from mutagen.id3 import COMM, TALB, TBPM, TCON, TDRC, TKEY, TPE1
from mutagen.mp4 import MP4
from mutagen.wave import WAVE

try:  # Pillow is only needed to convert PNG/WEBP/BMP to JPG
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover
    Image = None
    ImageOps = None

EXTS = {".mp3", ".flac", ".m4a", ".wav", ".aif", ".aiff", ".ogg", ".opus"}
ID3_EXTS = (".mp3", ".wav", ".aif", ".aiff")
CAMELOT_RE = re.compile(r"^0*(\d{1,2})\s*([AaBb])$")
PREFIX_RE = re.compile(r"^\d{1,2}[ABab] - ")
# classic-style key at the start of a name (D#m, C#, Bbm, F#min, Am...) + " - ". Does NOT touch Camelot / Open Key
OLDKEY_RE = re.compile(r"^[A-Ga-g][#b\u266f\u266d]?(?:min|minor|maj|major|m|M)? - ")
NOTE_RE = re.compile(r"^([A-Ga-g])\s*([#b♯♭]?)\s*(m|min|minor|maj|major|M)?$")
PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
MINOR = {9: "8A", 4: "9A", 11: "10A", 6: "11A", 1: "12A", 8: "1A",
         3: "2A", 10: "3A", 5: "4A", 0: "5A", 7: "6A", 2: "7A"}
MAJOR = {0: "8B", 7: "9B", 2: "10B", 9: "11B", 4: "12B", 11: "1B",
         6: "2B", 1: "3B", 8: "4B", 3: "5B", 10: "6B", 5: "7B"}

COVER_MAX = 1400            # longest side when re-encoding is required (px)
COVER_QUALITY = 92
COVER_KEEP_BYTES = 2 << 20  # RGB JPEGs smaller than this are embedded unchanged
COVER_NAMES = ("cover", "folder", "front", "album", "albumart", "artwork", "art",
               "thumb", "thumbnail")
IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
PNG_SIG = b"\x89PNG\r\n\x1a\n"
ERR_SHOW = 200              # max errors printed at the end of the log (full list in errors.txt)


# ---------------------------------------------------------------- helpers
def to_camelot(raw):
    if not raw:
        return None
    s = str(raw).strip()
    m = CAMELOT_RE.match(s)
    if m:
        n = int(m.group(1))
        return f"{n}{m.group(2).upper()}" if 1 <= n <= 12 else None
    m = NOTE_RE.match(s)
    if not m:
        return None
    letter, acc, mode = m.groups()
    pc = PC[letter.upper()]
    if acc in ("#", "♯"):
        pc += 1
    elif acc in ("b", "♭"):
        pc -= 1
    pc %= 12
    return (MINOR if mode in ("m", "min", "minor") else MAJOR).get(pc)


def safe(name):
    """Valid Windows file name (keeps Chinese/Thai/... characters)."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    return name.rstrip(" .") or "_"


def clean(s):
    """Clean a string for display: bad bytes (surrogateescape) become the replacement character."""
    try:
        return s.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    except UnicodeEncodeError:
        return s.encode("utf-8", "replace").decode("utf-8")


def _has_surrogate(s):
    return any("\udc80" <= c <= "\udcff" for c in s)


_SPECIAL = {
    "\u0111": "d", "\u0110": "D", "\u00f0": "d", "\u00d0": "D",
    "\u00f8": "o", "\u00d8": "O", "\u0142": "l", "\u0141": "L",
    "\u00e6": "ae", "\u00c6": "AE", "\u0153": "oe", "\u0152": "OE",
    "\u00df": "ss", "\u0127": "h", "\u0126": "H", "\u0131": "i",
    "\u00fe": "th", "\u00de": "Th",
}


def no_accent(s):
    """Strip accents from Latin letters (Vietnamese, French...). Does NOT touch Thai/Chinese/Japanese/Korean:
    Thai tone marks, Japanese dakuten... are combining marks too but are part of the letter."""
    s = unicodedata.normalize("NFC", s)
    out, prev_latin = [], False
    for c in s:
        if c in _SPECIAL:
            out.append(_SPECIAL[c])
            prev_latin = True
            continue
        if unicodedata.category(c) == "Mn":
            if not prev_latin:  # combining mark of another script: keep as is
                out.append(c)
            continue
        try:
            name = unicodedata.name(c)
        except ValueError:
            name = ""
        if name.startswith("LATIN"):
            d = unicodedata.normalize("NFD", c)
            out.append("".join(x for x in d if unicodedata.category(x) != "Mn") or c)
            prev_latin = True
        else:
            out.append(c)
            prev_latin = False
    return "".join(out)


def legacy_suspect(text):
    """text was read as latin-1 (1 byte = 1 character). True if it looks MIS-ENCODED
    (GBK/TIS-620/UTF-8 declared as latin-1). Real Latin titles ('ÁO DÀI', 'Café') -> False."""
    if text.isascii():
        return False
    try:
        raw = text.encode("latin-1")
    except UnicodeEncodeError:
        return False
    if any(0x80 <= b <= 0x9F for b in raw):
        return True
    if re.search(r"[\u00a1-\u00fe]{3,}", text):
        return True
    try:
        raw.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def strip_old_keys(text, limit=3):
    """Remove classic keys at the start of the string (D#m - / C# - / Am - ...), at most 'limit' times."""
    for _ in range(limit):
        t2 = OLDKEY_RE.sub("", text, count=1)
        if t2 == text:
            break
        text = t2
    return text


def new_title(old, key, fallback, strip_old=False):
    """Remove the old prefix (if any), then add the new key prefix."""
    base = PREFIX_RE.sub("", old or "", count=1)
    if strip_old:
        base = PREFIX_RE.sub("", strip_old_keys(base), count=1)
    base = base.strip() or fallback
    return f"{key} - {base}"


# ---------------------------------------------------------------- read keys
def read_key_from_tag(path):
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".m4a":
            tags = MP4(path).tags or {}
            for k in ("----:com.apple.iTunes:initialkey", "----:com.apple.iTunes:KEY"):
                if k in tags:
                    v = tags[k][0]
                    return v.decode("utf-8", "ignore") if isinstance(v, bytes) else str(v)
            return None
        if ext in (".mp3", ".wav", ".aif", ".aiff"):
            try:
                id3 = ID3(path)
            except Exception:
                id3 = getattr(MFile(path), "tags", None)
            if id3 and "TKEY" in id3:
                return str(id3["TKEY"].text[0])
            return None
        f = MFile(path)
        if f and f.tags:
            for k in ("initialkey", "INITIALKEY", "key", "KEY"):
                if k in f.tags:
                    v = f.tags[k]
                    return v[0] if isinstance(v, list) else str(v)
    except Exception:
        return None
    return None


def _norm_path(p):
    # NFC: Vietnamese/Thai text may be stored decomposed (NFD) in the XML or on disk
    return os.path.normcase(os.path.normpath(unicodedata.normalize("NFC", p)))


def load_rekordbox_xml(xml_path):
    """Read Tonality from rekordbox.xml. Returns (by_path, by_file_name)."""
    by_path, by_name = {}, {}
    for t in ET.parse(xml_path).getroot().iter("TRACK"):
        loc, ton = t.get("Location"), (t.get("Tonality") or "").strip()
        if not loc or not ton:
            continue
        p = urllib.parse.unquote(loc)
        p = re.sub(r"^file://localhost/", "", p, flags=re.I)
        p = re.sub(r"^file:///", "", p, flags=re.I)
        p = _norm_path(p)
        by_path[p] = ton
        name = PREFIX_RE.sub("", os.path.basename(p), count=1)
        if name not in by_name:
            by_name[name] = ton
        elif by_name[name] != ton:
            by_name[name] = ""  # same name but different keys: do not guess by name (avoids assigning the wrong key)
    return by_path, by_name


def key_from_xml(rb, full):
    """Find the key in the XML: by full path, otherwise by file name."""
    by_path, by_name = rb
    ton = by_path.get(_norm_path(full))
    if not ton:
        name = PREFIX_RE.sub("", os.path.basename(_norm_path(full)), count=1)
        ton = by_name.get(name)
    return to_camelot(ton)


# ---------------------------------------------------------------- WAV INFO
def _wav_chunks(f):
    f.seek(0)
    hdr = f.read(12)
    if len(hdr) < 12 or hdr[:4] != b"RIFF" or hdr[8:12] != b"WAVE":
        raise ValueError("not a standard RIFF WAV")
    f.seek(0, 2)
    end = f.tell()
    chunks, pos = [], 12
    while pos + 8 <= end:
        f.seek(pos)
        cid, size = struct.unpack("<4sI", f.read(8))
        if pos + 8 + size > end:
            raise ValueError("WAV is truncated or a chunk declares a wrong size; skipped to avoid damaging the file")
        chunks.append((cid, size, pos + 8))
        pos += 8 + size + (size & 1)
    return chunks


def _parse_info(f, off, size):
    f.seek(off)
    data = f.read(size)
    if data[:4] != b"INFO":
        return None
    items, i = [], 4
    while i + 8 <= len(data):
        cid, sz = struct.unpack("<4sI", data[i:i + 8])
        items.append([cid, data[i + 8:i + 8 + sz]])
        i += 8 + sz + (sz & 1)
    return items


def _build_info(items):
    body = b"INFO"
    for cid, val in items:
        val = val.rstrip(b"\x00") + b"\x00"
        body += cid + struct.pack("<I", len(val)) + val + (b"\x00" if len(val) & 1 else b"")
    return b"LIST" + struct.pack("<I", len(body)) + body


def _dec(b):
    # non-UTF-8 bytes (legacy GBK/TIS-620... encodings) are kept via surrogateescape,
    # so writing back produces EXACTLY the original bytes and text is not corrupted
    return b.rstrip(b"\x00").decode("utf-8", "surrogateescape")


def _enc(s):
    return s.encode("utf-8", "surrogateescape")


TAIL_LIMIT = 64 << 20  # below this size write in place instead of copying the whole WAV file


def _wav_full_rewrite(path, chunks, info_idx, info):
    """Slow path: copy the whole file to a temp file (used when the data after the INFO chunk is too large)."""
    tmp = path + ".kp_tmp"
    try:
        with open(path, "rb") as f, open(tmp, "wb") as out:
            out.write(b"RIFF\0\0\0\0WAVE")
            total = 4
            for k, (cid, size, off) in enumerate(chunks):
                if k in info_idx:
                    continue
                out.write(struct.pack("<4sI", cid, size))
                f.seek(off)
                left = size
                while left > 0:
                    b = f.read(min(1 << 20, left))
                    if not b:
                        raise IOError("truncated WAV file")
                    out.write(b)
                    left -= len(b)
                if size & 1:
                    out.write(b"\x00")
                total += 8 + size + (size & 1)
            out.write(info)
            total += len(info)
            out.seek(4)
            out.write(struct.pack("<I", total))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _verify_wav(path, expected):
    """Verify after writing: RIFF size matches and Title reads back correctly."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(4)
        riff = struct.unpack("<I", f.read(4))[0]
    if riff != size - 8:
        raise IOError("RIFF size mismatch after writing")
    if wav_info_title(path) != expected:
        raise IOError("WAV Title mismatch on re-read")


def _wav_info_raw(path):
    with open(path, "rb") as f:
        chunks = _wav_chunks(f)
        raw = b""
        for cid, size, off in chunks:
            if cid == b"LIST":
                it = _parse_info(f, off, size)
                if it:
                    for c, v in it:
                        if c == b"INAM":
                            raw = v.rstrip(b"\x00")
    return raw


def wav_info_get(path):
    """Read INFO Title -> (text, kind). kind 'utf8' or 'ansi' (non-UTF-8 bytes, text is
    latin-1 so writing back produces EXACTLY the old bytes)."""
    raw = _wav_info_raw(path)
    try:
        return raw.decode("utf-8"), "utf8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "ansi"


def wav_info_set(path, text, kind="utf8"):
    data = text.encode("utf-8")
    if kind == "ansi":
        try:
            data = text.encode("latin-1")
        except UnicodeEncodeError:
            pass
    wav_info_title(path, data)


def wav_info_title(path, new=None):
    """Read (new=None) or write the Title (INAM) in the WAV LIST/INFO chunk so Rekordbox
    can read it. Only the tail of the file (after the INFO chunk) is rewritten, audio data is untouched."""
    with open(path, "rb") as f:
        chunks = _wav_chunks(f)
        items, info_idx = [], []
        for k, (cid, size, off) in enumerate(chunks):
            if cid == b"LIST":
                it = _parse_info(f, off, size)
                if it is not None:
                    info_idx.append(k)
                    items += it
    old = ""
    for cid, val in items:
        if cid == b"INAM":
            old = _dec(val)
    if new is None:
        return old
    items = [it for it in items if it[0] != b"INAM"]
    raw_new = bytes(new) if isinstance(new, (bytes, bytearray)) else _enc(new)
    items.insert(0, [b"INAM", raw_new])
    info = _build_info(items)
    new = _dec(raw_new)

    k0 = info_idx[0] if info_idx else len(chunks)
    skip = set(info_idx)
    tail = [c for k, c in enumerate(chunks) if k >= k0 and k not in skip]
    tail_bytes = sum(8 + s + (s & 1) for _, s, _ in tail)
    if tail_bytes > TAIL_LIMIT:
        _wav_full_rewrite(path, chunks, set(info_idx), info)
        _verify_wav(path, new)
        return old
    if k0 < len(chunks):
        start = chunks[k0][2] - 8
    else:
        start = 12 + sum(8 + s + (s & 1) for _, s, _ in chunks)
    with open(path, "r+b") as f:
        blobs = []
        for cid, size, off in tail:
            f.seek(off)
            body = f.read(size)
            if len(body) < size:
                raise IOError("truncated WAV file")
            blobs.append(struct.pack("<4sI", cid, size) + body + (b"\x00" if size & 1 else b""))
        payload = b"".join(blobs) + info
        f.seek(start)
        f.write(payload)
        f.truncate()
        f.seek(4)
        f.write(struct.pack("<I", start + len(payload) - 8))
    _verify_wav(path, new)
    return old


# ---------------------------------------------------------------- ID3
def _pad(info):
    """For mutagen: write in place if the new tag fits the old space (audio is not moved).
    Otherwise add 4KB of padding so it does not need moving next time."""
    return info.padding if info.padding >= 0 else 4096


def _id3_ver(tags):
    """Keep the file's ID3 version (2.3 or 2.4)."""
    try:
        v = tags.version[1]
    except Exception:
        return 3
    return v if v in (3, 4) else 3


def _frame_enc(fr):
    try:
        return int(fr.encoding)
    except Exception:
        return 1


def make_tit2(fr, new, ver):
    return make_text_frame(TIT2, fr, new, ver)


def make_text_frame(cls, fr, new, ver):
    """Create a new text frame. If the old frame used latin-1 (legacy encoding, e.g. GBK/TIS-620
    declared as latin-1), KEEP latin-1 so the original bytes do not change; otherwise UTF-16 (ID3v2.3)
    or UTF-8 (ID3v2.4) to hold Vietnamese/Chinese/Thai text."""
    if fr is not None and _frame_enc(fr) == 0:
        try:
            new.encode("latin-1")
            return cls(encoding=0, text=new)
        except UnicodeEncodeError:
            pass
    return cls(encoding=1 if ver == 3 else 3, text=new)


class Id3Handle:
    """Open the ID3 tag of mp3 / wav / aiff the same way."""

    def __init__(self, path):
        self.path = path
        self.ext = os.path.splitext(path)[1].lower()
        self.f = None
        self.created = False
        if self.ext == ".mp3":
            try:
                self.tags = ID3(path)
                self.ver = _id3_ver(self.tags)
            except ID3NoHeaderError:
                self.tags = ID3()
                self.ver = 3
                self.created = True
        else:
            self.f = WAVE(path) if self.ext == ".wav" else AIFF(path)
            if self.f.tags is None:
                self.f.add_tags()
                self.created = True
                self.ver = 3
            else:
                self.ver = _id3_ver(self.f.tags)
            self.tags = self.f.tags

    def title(self):
        fr = self.tags.get("TIT2")
        text = str(fr.text[0]) if fr is not None and fr.text else ""
        return fr, text

    def save(self):
        if self.f is None:
            self.tags.save(self.path, v2_version=self.ver, padding=_pad)
        else:
            try:
                self.f.save(v2_version=self.ver)
            except TypeError:
                self.f.save()

    def reload_tags(self):
        if self.f is None:
            return ID3(self.path)
        f = WAVE(self.path) if self.ext == ".wav" else AIFF(self.path)
        return f.tags


def _verify_id3(h, title=None, cover=False):
    tags = h.reload_tags()
    if tags is None:
        raise IOError("re-reading tags failed")
    if title is not None:
        fr = tags.get("TIT2")
        if fr is None or not fr.text or str(fr.text[0]) != title:
            raise IOError("Title mismatch on re-read")
    if cover:
        pics = tags.getall("APIC")
        if not pics or not pics[0].data:
            raise IOError("cover mismatch on re-read")


# ---------------------------------------------------------------- cover
_dir_cache = {}
_dir_lock = threading.Lock()


def clear_caches():
    with _dir_lock:
        _dir_cache.clear()
    _cover_bytes.cache_clear()


def _list_dir(d):
    with _dir_lock:
        v = _dir_cache.get(d)
    if v is None:
        try:
            names = os.listdir(d)
        except OSError:
            names = []
        v = {}
        for n in names:
            v.setdefault(unicodedata.normalize("NFC", n).lower(), n)
        with _dir_lock:
            _dir_cache[d] = v
    return v


def find_cover(song, default=None):
    """Find a cover: image named like the track -> cover/folder/front... in the folder -> default image."""
    d = os.path.dirname(song)
    lst = _list_dir(d)
    stem = os.path.splitext(os.path.basename(song))[0]
    stems = [stem]
    s2 = PREFIX_RE.sub("", stem, count=1)
    if s2 != stem:
        stems.append(s2)
    for names in (stems, COVER_NAMES):
        for st in names:
            for ext in IMG_EXTS:
                n = lst.get(unicodedata.normalize("NFC", st + ext).lower())
                if n:
                    return os.path.join(d, n)
    if default and os.path.isfile(default):
        return default
    return None


def _flatten(im):
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        return bg
    return im.convert("RGB")


def normalize_cover(data, force=False):
    """Convert the image to baseline RGB JPEG (readable by Rekordbox/CDJ). PNG/WEBP/BMP -> JPG.
    A valid, small RGB JPEG is kept byte for byte (no recompression, no quality loss)."""
    if Image is None:
        if data[:3] == b"\xff\xd8\xff" and not force:
            return data
        raise RuntimeError("Pillow is required to convert images to JPG (pip install pillow)")
    im = Image.open(io.BytesIO(data))
    fmt = im.format
    progressive = bool(im.info.get("progressive") or im.info.get("progression"))
    im.load()
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:
        pass
    keep = (fmt == "JPEG" and im.mode == "RGB" and not progressive and not force
            and max(im.size) <= COVER_MAX and len(data) <= COVER_KEEP_BYTES)
    if keep:
        return data
    im = _flatten(im)
    if max(im.size) > COVER_MAX:
        im.thumbnail((COVER_MAX, COVER_MAX), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=COVER_QUALITY, optimize=True, progressive=False)
    return buf.getvalue()


@lru_cache(maxsize=64)
def _cover_bytes(path, mtime, size):
    with open(path, "rb") as f:
        return normalize_cover(f.read())


def cover_bytes(path):
    st = os.stat(path)
    return _cover_bytes(path, st.st_mtime_ns, st.st_size)


def _is_png(pic):
    mime = (getattr(pic, "mime", "") or "").lower()
    return mime in ("image/png", "image/x-png", "png") or bytes(pic.data[:8]) == PNG_SIG


def _cover_edit(h, path, o, dry):
    """Update the cover in the tag. Returns (status, changed, source_image_name).
    status: embedded | converted | has | nocover"""
    pics = h.tags.getall("APIC")
    want_new = (not pics) or bool(o.get("overwrite"))
    src = find_cover(path, o.get("default")) if want_new else None
    if src:
        if not dry:
            data = cover_bytes(src)
            h.tags.setall("APIC", [APIC(encoding=0, mime="image/jpeg", type=3, desc="", data=data)])
        return "embedded", True, os.path.basename(src)
    if pics:
        out, conv = [], 0
        for p in pics:
            if _is_png(p):
                conv += 1
                if dry:
                    out.append(p)
                else:
                    jpg = normalize_cover(bytes(p.data), force=True)
                    out.append(APIC(encoding=p.encoding, mime="image/jpeg", type=p.type,
                                    desc=p.desc, data=jpg))
            else:
                out.append(p)
        if conv:
            if not dry:
                h.tags.setall("APIC", out)
            return "converted", True, ""
        return "has", False, ""
    return "nocover", False, ""


# ---------------------------------------------------------------- rename
_rename_lock = threading.Lock()


def rename_unique(src, dst):
    """Rename, NEVER overwrite. A lock stops 2 threads that produce the same name from racing.
    Returns False if dst already exists."""
    with _rename_lock:
        if os.path.exists(dst):
            return False
        os.rename(src, dst)
        return True


# ---------------------------------------------------------------- write tags
def process_file(path, key=None, cover=None, dry=False, title_fn=None, strip_old=False):
    """Write 'KEY - ' into Title and/or embed a cover with only ONE open/save of the file.
    key=None: leave Title alone. cover=None: leave the cover alone.
    title_fn: Title transform (e.g. no_accent) applied before adding the key; skipped for legacy-encoded tags.
    Returns dict: title=(old,new)|None, title_same, cover=status|None, cover_src, legacy."""
    ext = os.path.splitext(path)[1].lower()
    out = {"title": None, "title_same": False, "cover": None, "cover_src": "", "legacy": False, "accent": False}
    fallback = PREFIX_RE.sub("", os.path.splitext(os.path.basename(path))[0], count=1)
    if strip_old:
        fallback = strip_old_keys(fallback) or fallback

    if ext in ID3_EXTS:
        h = Id3Handle(path)
        changed, wav_new, new_t = False, None, None
        if key:
            fr, old = h.title()
            info_old, info_kind = wav_info_get(path) if ext == ".wav" else ("", "utf8")
            base_old = old or info_old
            orig_old = base_old
            if title_fn is not None:
                if ((_frame_enc(fr) == 0 and legacy_suspect(old))
                        or (info_kind == "ansi" and legacy_suspect(info_old))):
                    out["legacy"] = True  # legacy encoding: keep the text
                    out["legacy_text"] = base_old
                else:
                    stripped = title_fn(base_old)
                    out["accent"] = stripped != base_old
                    base_old = stripped
            new_t = new_title(base_old, key, fallback, strip_old)
            if old != new_t:
                h.tags.setall("TIT2", [make_tit2(fr, new_t, h.ver)])
                changed = True
            if ext == ".wav" and info_old != new_t:
                wav_new = new_t
            if old != new_t or wav_new is not None:
                out["title"] = (orig_old, new_t)
            else:
                out["title_same"] = True
        cover_changed = False
        if cover is not None:
            st, cover_changed, src = _cover_edit(h, path, cover, dry)
            out["cover"], out["cover_src"] = st, src
            changed = changed or cover_changed
        if not dry:
            if changed:
                h.save()
                _verify_id3(h, title=new_t if (key and new_t) else None, cover=cover_changed)
            if wav_new is not None:
                wav_info_set(path, wav_new, info_kind if key else "utf8")
        return out

    f = MFile(path, easy=True)  # flac, m4a
    if key and f is not None:
        if f.tags is None:
            f.add_tags()
        old = (f.tags.get("title") or [""])[0]
        stripped = title_fn(old) if title_fn else old
        out["accent"] = stripped != old
        new_t = new_title(stripped, key, fallback, strip_old)
        if old != new_t:
            out["title"] = (old, new_t)
            if not dry:
                f.tags["title"] = new_t
                f.save()
        else:
            out["title_same"] = True
    if cover is not None:
        out["cover"] = "unsupported"
    return out


def strip_title(path, dry=False):
    """Remove the 'KEY - ' prefix from Title (including the WAV INFO chunk). Returns (old, new) or None."""
    ext = os.path.splitext(path)[1].lower()
    if ext in ID3_EXTS:
        h = Id3Handle(path)
        fr, old = h.title()
        info_old, info_kind = wav_info_get(path) if ext == ".wav" else ("", "utf8")
        res = None
        if old and PREFIX_RE.match(old):
            new = PREFIX_RE.sub("", old, count=1)
            if not dry:
                h.tags.setall("TIT2", [make_tit2(fr, new, h.ver)])
                h.save()
                _verify_id3(h, title=new)
            res = (old, new)
        if info_old and PREFIX_RE.match(info_old):
            new2 = PREFIX_RE.sub("", info_old, count=1)
            if not dry:
                wav_info_set(path, new2, info_kind)
            res = res or (info_old, new2)
        return res
    f = MFile(path, easy=True)
    if f is None or f.tags is None:
        return None
    old = (f.tags.get("title") or [""])[0]
    if not PREFIX_RE.match(old):
        return None
    new = PREFIX_RE.sub("", old, count=1)
    if not dry:
        f.tags["title"] = new
        f.save()
    return old, new


def transform_titles(path, fn, dry=False):
    """Apply fn(title)->new title to Title. Returns ("changed", old, new) | ("legacy", old, None) | None.
    'legacy' = mis-encoded text (GBK/TIS-620... declared as latin-1): skipped to avoid corruption.
    EMPTY Title -> use the file name (accents stripped), because Rekordbox shows the file name when there is no Title."""
    ext = os.path.splitext(path)[1].lower()
    fallback = os.path.splitext(os.path.basename(path))[0]
    if ext in ID3_EXTS:
        h = Id3Handle(path)
        fr, old = h.title()
        info_old, kind = wav_info_get(path) if ext == ".wav" else ("", "utf8")
        legacy, new, info_new = False, old, info_old
        if old:
            if _frame_enc(fr) == 0 and legacy_suspect(old):
                legacy = True
            else:
                new = fn(old)
        if info_old:
            if kind == "ansi" and legacy_suspect(info_old):
                legacy = True
            else:
                info_new = fn(info_old)
        if not old and not info_old:
            filled = fn(fallback)
            if filled != fallback:
                new = info_new = filled
                id3_chg, info_chg = True, ext == ".wav"
            else:
                id3_chg = info_chg = False
        else:
            id3_chg = bool(old) and new != old
            info_chg = bool(info_old) and info_new != info_old
        if id3_chg and not dry:
            h.tags.setall("TIT2", [make_tit2(fr, new, h.ver)])
            h.save()
            _verify_id3(h, title=new)
        if info_chg and not dry:
            wav_info_set(path, info_new, kind)
        if id3_chg or info_chg:
            return ("changed", old or info_old, new if id3_chg else info_new)
        if legacy:
            return ("legacy", old or info_old, None)
        return None
    f = MFile(path, easy=True)  # flac, m4a, ogg
    if f is None:
        return None
    old = (f.tags.get("title") or [""])[0] if f.tags is not None else ""
    base = old or fallback
    new = fn(base)
    if new == base:
        return None
    if not dry:
        if f.tags is None:
            f.add_tags()
        f.tags["title"] = new
        f.save()
    return ("changed", old, new)


# ---------------------------------------------------------------- edit tags (context menu)
TAG_FIELDS = ("title", "artist", "album", "genre", "year", "bpm", "key", "comment")
_ID3_TEXT = {"title": ("TIT2", TIT2), "artist": ("TPE1", TPE1), "album": ("TALB", TALB), "genre": ("TCON", TCON),
             "year": ("TDRC", TDRC), "bpm": ("TBPM", TBPM), "key": ("TKEY", TKEY)}
_MP4_KEYS = {"title": "\xa9nam", "artist": "\xa9ART", "album": "\xa9alb", "genre": "\xa9gen", "year": "\xa9day",
             "bpm": "tmpo", "key": "----:com.apple.iTunes:initialkey", "comment": "\xa9cmt"}
_VORBIS_KEYS = {"title": "title", "artist": "artist", "album": "album", "genre": "genre", "year": "date",
                "bpm": "bpm", "key": "initialkey", "comment": "comment"}


def bad_tag(changes):
    """Name of the field with an invalid value, None if valid (empty value = delete the field)."""
    year, bpm = changes.get("year"), changes.get("bpm")
    if year and not re.match(r"^\d{4}(-\d\d(-\d\d)?)?$", year):
        return "year"
    if bpm and not re.match(r"^\d{1,3}(\.\d{1,3})?$", bpm):
        return "bpm"
    return None


def _first(v):
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    if isinstance(v, bytes):
        v = v.decode("utf-8", "replace")
    return "" if v is None else str(v)


def read_tags(path):
    """dict TAG_FIELDS -> string ("" if absent)."""
    ext = os.path.splitext(path)[1].lower()
    out = dict.fromkeys(TAG_FIELDS, "")
    if ext in ID3_EXTS:
        h = Id3Handle(path)  # read only, no save
        for field, (fid, _cls) in _ID3_TEXT.items():
            fr = h.tags.get(fid)
            if fr is not None and fr.text:
                out[field] = str(fr.text[0])
        for fr in h.tags.getall("COMM"):
            if not fr.desc and fr.text:
                out["comment"] = str(fr.text[0])
                break
        if ext == ".wav" and not out["title"]:
            out["title"] = wav_info_get(path)[0]
        return out
    f = MFile(path)
    if f is None:
        raise ValueError("unsupported file format")
    keys = _MP4_KEYS if ext == ".m4a" else _VORBIS_KEYS
    for field, k in keys.items():
        if f.tags is not None and k in f.tags:
            out[field] = _first(f.tags[k])
    return out


def write_tags(path, changes):
    """Write only the fields in `changes` (strings; empty = delete), then re-read to verify."""
    changes = {k: v.strip() for k, v in changes.items() if k in TAG_FIELDS}
    if bad_tag(changes):
        raise ValueError(f"invalid value: {bad_tag(changes)}")
    if not changes:
        return
    ext = os.path.splitext(path)[1].lower()
    if ext == ".m4a" and changes.get("bpm"):
        changes["bpm"] = str(int(round(float(changes["bpm"]))))  # tmpo only stores integers
    if ext in ID3_EXTS:
        info_kind = wav_info_get(path)[1] if ext == ".wav" else "utf8"
        h = Id3Handle(path)
        for field, value in changes.items():
            if field == "comment":
                for k in [k for k, fr in h.tags.items() if k.startswith("COMM") and not fr.desc]:
                    del h.tags[k]
                if value:
                    h.tags.add(COMM(encoding=1 if h.ver == 3 else 3, lang="eng", desc="", text=value))
                continue
            fid, cls = _ID3_TEXT[field]
            old = h.tags.get(fid)
            if value:
                h.tags.setall(fid, [make_text_frame(cls, old, value, h.ver)])
            else:
                h.tags.delall(fid)
        if h.ver == 3:
            h.tags.update_to_v23()  # so the year is written as TYER, correct for 2.3
        h.save()
        if ext == ".wav" and "title" in changes:  # Rekordbox reads the WAV Title from the INFO chunk
            wav_info_set(path, changes["title"], info_kind)
    else:
        f = MFile(path)
        if f is None:
            raise ValueError("unsupported file format")
        if f.tags is None:
            f.add_tags()
        keys = _MP4_KEYS if ext == ".m4a" else _VORBIS_KEYS
        for field, value in changes.items():
            k = keys[field]
            if not value:
                if k in f.tags:
                    del f.tags[k]
            elif ext == ".m4a" and field == "bpm":
                f.tags[k] = [int(value)]
            elif ext == ".m4a" and field == "key":
                f.tags[k] = [value.encode("utf-8")]
            else:
                f.tags[k] = [value]
        f.save()
    now = read_tags(path)
    wrong = [k for k, v in changes.items() if now[k] != v]
    if wrong:
        raise IOError("tags mismatch on re-read: " + ", ".join(wrong))


# ---------------------------------------------------------------- settings
_SKIP_DIRS = {"$recycle.bin", "system volume information", "@eadir", ".trash", ".spotlight-v100", "_duplicates"}


def scan_music(root, stop=None):
    """Recursive scan with os.scandir: returns (files, folder_count, folder_errors). Does not follow folder
    symlinks (avoids loops), skips recycle bin/system folders and macOS '._*' junk files."""
    files, dirs, errs = [], 0, []
    stack = [root]
    while stack:
        if stop is not None and stop.is_set():
            break
        d = stack.pop()
        dirs += 1
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError as e:
            errs.append((d, f"{type(e).__name__}: {e}", "scan"))
            continue
        for en in entries:
            try:
                if en.is_dir(follow_symlinks=False):
                    if en.name.lower() not in _SKIP_DIRS:
                        stack.append(en.path)
                elif en.name.startswith("._"):
                    continue
                elif os.path.splitext(en.name)[1].lower() in EXTS and en.is_file():
                    files.append(en.path)
            except OSError as e:
                errs.append((en.path, f"{type(e).__name__}: {e}", "scan"))
    files.sort()
    return files, dirs, errs


# ---------------------------------------------------------------- duplicate finder
_VER_RE = re.compile(r"(?<![a-z0-9])(?:version|ver|v)\s*\.?\s*(\d{1,3})(?![a-z0-9])", re.I)
_COPY_RE = re.compile(r"(?:\s*[-_]?\s*(?:\(\s*\d{1,2}\s*\)|copy(?:\s*\(?\d*\)?)?|ban sao))+\s*$")
LOSSLESS = {".wav", ".flac", ".aif", ".aiff"}
_BPM_RE = re.compile(r"^\s*\d{3}\s*-\s*")
_TAGNOISE_RE = re.compile(r"(?<![a-z0-9])(?:hd|hai\s*pham)(?![a-z0-9])")
_EMPTY_BR_RE = re.compile(r"[(\[{][\s\-_]*[)\]}]")
STEP3_WINDOW = 10           # when duration is not required, still only compare tracks differing by at most this many seconds
FP_SECONDS = 180            # seconds from the start fed to fpcalc
FP_MAX_BER = 0.15           # max differing-bit ratio to count as the same recording (random ~0.5)
FP_MAX_SHIFT = 80           # max start offset between tracks (~10 s)
FP_MIN_ITEMS = 40           # minimum overlap (~5 s)


def dup_name(stem):
    """Normalize a name for comparison: drop leading key, accents, case, copy suffixes '(1)' / 'Copy'.
    VERSION suffixes (v1, v2, ver2, version 3) are NOT dropped: returned separately so v2 and v3 are not merged.
    Returns (normalized_name, version)."""
    s = PREFIX_RE.sub("", stem, count=1)
    s = strip_old_keys(s)
    s = _BPM_RE.sub("", s, count=1)
    s = strip_old_keys(s)
    s = no_accent(unicodedata.normalize("NFKC", s)).lower()
    s = _TAGNOISE_RE.sub(" ", s)
    s = _EMPTY_BR_RE.sub(" ", s).strip(" -_")
    for _ in range(3):
        s2 = _COPY_RE.sub("", s).strip()
        if s2 == s:
            break
        s = s2
    found = _VER_RE.findall(s)
    ver = f"v{int(found[-1])}" if found else ""
    s = _VER_RE.sub(" ", s)
    # keep letters/digits/combining marks (Thai, Chinese...), turn everything else into spaces
    s = "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or stem.lower(), ver


def dup_info(path):
    """Read duration (s), size, bitrate from the file header (fast, no audio decoding)."""
    f = MFile(path)
    info = getattr(f, "info", None) if f is not None else None
    length = float(getattr(info, "length", 0) or 0)
    if length <= 0:
        raise ValueError("cannot read duration")
    return make_info(path, length, float(getattr(info, "bitrate", 0) or 0))


def make_info(path, length, br):
    """Info of one file from duration + bitrate (read from the file or cache); name / version recomputed each time."""
    size = os.path.getsize(path)
    ext = os.path.splitext(path)[1].lower()
    name, ver = dup_name(os.path.splitext(os.path.basename(path))[0])
    return {"path": path, "name": name, "ver": ver, "dur": length, "size": size, "ext": ext,
            "mtime": os.path.getmtime(path), "br": br or size * 8.0 / length}


class DupCache:
    """Per-file cache of duration / bitrate / fingerprint (SQLite). Recomputed when size or mtime changes.
    A broken cache (locked, corrupt, disk full) never breaks the scan."""
    EVERY = 20  # flush to disk after this many changes: survives a stop or crash midway

    def __init__(self, path=None):
        self.path = path or os.path.join(os.path.dirname(settings_path()), "dupcache.db")
        self.lock = threading.Lock()
        self.pending = 0
        self.db = self._open()

    def _open(self):
        for _attempt in range(2):
            db = None
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                db = sqlite3.connect(self.path, check_same_thread=False, timeout=5)
                db.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER,"
                           " dur REAL, br REAL, fp BLOB, fpsec INTEGER)")
                db.commit()
                return db
            except sqlite3.DatabaseError as e:
                if db is not None:
                    db.close()
                if isinstance(e, sqlite3.OperationalError):  # e.g. locked: keep the file, run without cache
                    return None
                try:
                    os.remove(self.path)  # corrupt file: recreate
                except OSError:
                    return None
            except Exception:
                return None
        return None

    @staticmethod
    def _key(path):
        st = os.stat(path)
        return os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns

    def _get(self, cols, path):
        if self.db is None:
            return None
        try:
            with self.lock:
                return self.db.execute(f"SELECT {cols} FROM files WHERE path=? AND size=? AND mtime=?",
                                       self._key(path)).fetchone()
        except Exception:
            return None

    def _put(self, sql, args):
        if self.db is None:
            return
        try:
            with self.lock:
                self.db.execute(sql, args())
                self.pending += 1
                if self.pending >= self.EVERY:
                    self.db.commit()
                    self.pending = 0
        except Exception:
            pass

    def get_info(self, path):
        row = self._get("dur, br", path)
        return row if row and row[0] and row[0] > 0 else None

    def put_info(self, path, dur, br):
        self._put("INSERT OR REPLACE INTO files (path, size, mtime, dur, br) VALUES (?,?,?,?,?)",
                  lambda: self._key(path) + (dur, br))

    def get_fp(self, path):
        row = self._get("fp, fpsec", path)
        if not row or not row[0] or row[1] != FP_SECONDS or len(row[0]) % 4:
            return None
        return array("I", row[0]).tolist()

    def put_fp(self, path, fp):
        self._put("UPDATE files SET fp=?, fpsec=? WHERE path=? AND size=? AND mtime=?",
                  lambda: (array("I", fp).tobytes(), FP_SECONDS) + self._key(path))

    def close(self):
        if self.db is None:
            return
        try:
            with self.lock:
                self.db.commit()
                self.db.close()
        except Exception:
            pass
        self.db = None


def load_xml_paths(xml_path):
    """Set of paths of all tracks in rekordbox.xml (to know which files are in Rekordbox)."""
    out = set()
    for t in ET.parse(xml_path).getroot().iter("TRACK"):
        loc = t.get("Location")
        if loc:
            p = urllib.parse.unquote(loc)
            p = re.sub(r"^file://localhost/", "", p, flags=re.I)
            p = re.sub(r"^file:///", "", p, flags=re.I)
            out.add(_norm_path(p))
    return out


def _by_path(items):
    return sorted(items, key=lambda x: x["path"].lower())


def name_groups(infos):
    """Group tracks with the same normalized name AND the same version."""
    by = {}
    for it in infos:
        by.setdefault((it["name"], it["ver"]), []).append(it)
    return [_by_path(by[k]) for k in sorted(by) if len(by[k]) > 1]


def _by_version(infos):
    """Split by version, each part sorted by duration (rounded seconds, as shown in the table)."""
    by = {}
    for it in infos:
        by.setdefault(it["ver"], []).append(it)
    return [sorted(by[v], key=lambda x: (round(x["dur"]), x["path"].lower())) for v in sorted(by)]


def duration_groups(infos, tol):
    """Split into same-version groups where the whole group differs by <= tol seconds (no chaining)."""
    out = []
    for items in _by_version(infos):
        i = 0
        while i < len(items):
            j = i + 1
            while j < len(items) and round(items[j]["dur"]) - round(items[i]["dur"]) <= tol:
                j += 1
            if j - i > 1:
                out.append(_by_path(items[i:j]))
            i = j
    return out


def candidate_lists(infos, tol):
    """Fingerprint comparison candidates when the name is not required. Returns (items, near): near[i] = range of j > i with the same version within tol seconds."""
    flat, near = [], []
    for items in _by_version(infos):
        base, j = len(flat), 0
        for i, a in enumerate(items):
            j = max(j, i + 1)
            while j < len(items) and round(items[j]["dur"]) - round(a["dur"]) <= tol:
                j += 1
            near.append(range(base + i + 1, base + j))
        flat.extend(items)
    return flat, near


# official Chromaprint build; SHA-256 is pinned so an unknown file is never run
FPCALC_URL = ("https://github.com/acoustid/chromaprint/releases/download/v1.5.1/"
              "chromaprint-fpcalc-1.5.1-windows-x86_64.zip")
FPCALC_SHA256 = "36b478e16aa69f757f376645db0d436073a42c0097b6bb2677109e7835b59bbc"


def fpcalc_dir():
    return os.path.join(os.path.dirname(settings_path()), "bin")


def can_download_fpcalc():
    return sys.platform == "win32"


def download_fpcalc(stop=None, progress=None):
    r"""Download fpcalc.exe into %APPDATA%\UltimateLibraryPlus\bin. Returns the path, None if stopped."""
    import urllib.request
    import zipfile
    buf = io.BytesIO()
    req = urllib.request.Request(FPCALC_URL, headers={"User-Agent": "UltimateLibraryPlus"})
    with urllib.request.urlopen(req, timeout=30) as r:
        total = int(r.headers.get("Content-Length") or 0)
        while True:
            if stop is not None and stop.is_set():
                return None
            chunk = r.read(64 * 1024)
            if not chunk:
                break
            buf.write(chunk)
            if buf.tell() > 20 << 20:
                raise RuntimeError("downloaded file is too large")
            if progress and total:
                progress(buf.tell(), total)
    data = buf.getvalue()
    if hashlib.sha256(data).hexdigest() != FPCALC_SHA256:
        raise RuntimeError("downloaded file failed the SHA-256 check, discarded")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        member = next(n for n in z.namelist() if n.rsplit("/", 1)[-1].lower() == "fpcalc.exe")
        exe = z.read(member)
    os.makedirs(fpcalc_dir(), exist_ok=True)
    dst = os.path.join(fpcalc_dir(), "fpcalc.exe")
    with open(dst + ".tmp", "wb") as f:
        f.write(exe)
    os.replace(dst + ".tmp", dst)
    return dst


def find_fpcalc():
    """fpcalc in PATH, next to the exe / .py file, or the copy the app downloaded."""
    app = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    return (shutil.which("fpcalc") or shutil.which("fpcalc", path=app)
            or shutil.which("fpcalc", path=fpcalc_dir()))


def fingerprint(path, exe, stop=None, timeout=120):
    """List of 32-bit integers from `fpcalc -raw`. None if stopped."""
    proc = subprocess.Popen([exe, "-raw", "-length", str(FP_SECONDS), path], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    waited = 0.0
    while True:
        try:
            out, err = proc.communicate(timeout=0.2)
            break
        except subprocess.TimeoutExpired:
            waited += 0.2
            halted = stop is not None and stop.is_set()
            if halted or waited >= timeout:
                proc.kill()
                proc.communicate()
                if halted:
                    return None
                raise RuntimeError("fpcalc timed out")
    for line in out.decode("ascii", "replace").splitlines():
        if line.startswith("FINGERPRINT="):
            fp = [int(x) & 0xFFFFFFFF for x in line[12:].split(",") if x.strip()]
            if fp:
                return fp
    raise RuntimeError(f"fpcalc error {proc.returncode}: {err.decode('utf-8', 'replace').strip()[:200]}")


def fp_ber(a, b, shift):
    """Ratio of differing bits when a[k + shift] aligns with b[k]. a, b: numpy uint32 arrays. 1.0 if the overlap is too short."""
    import numpy as np
    x, y = (a[shift:], b) if shift >= 0 else (a, b[-shift:])
    n = min(len(x), len(y))
    if n < FP_MIN_ITEMS or n < 0.8 * min(len(a), len(b)) - FP_MAX_SHIFT:
        return 1.0
    return float(np.unpackbits((x[:n] ^ y[:n]).view(np.uint8)).sum()) / (32.0 * n)


def audio_matches(fps, near, stop=None, progress=None):
    """Compare fingerprints of candidate pairs. fps[i]: list of ints or None. Returns [(i, j)] with the same audio.
    Fast filtering via an inverted index (top 20 bits) instead of comparing every pair; BER only for pairs with matches."""
    import numpy as np
    arrs = [None if f is None else np.asarray(f, np.uint32) for f in fps]
    index = {}
    for i, a in enumerate(arrs):
        if a is not None:
            for pos, h in enumerate((a >> 12).tolist()):
                index.setdefault(h, []).append((i, pos))
    out = []
    for i, a in enumerate(arrs):
        if stop is not None and stop.is_set():
            break
        if progress:
            progress(i + 1, len(arrs))
        if a is None or not near[i]:
            continue
        lo, hi = near[i].start, near[i].stop
        votes = {}
        for pos, h in enumerate((a >> 12).tolist()):
            bucket = index[h]
            if len(bucket) > 200:  # silence / repeated parts: do not help to discriminate
                continue
            for j, pj in bucket:
                if lo <= j < hi and -FP_MAX_SHIFT <= pos - pj <= FP_MAX_SHIFT:
                    votes[j, pos - pj] = votes.get((j, pos - pj), 0) + 1
        best = {}
        for (j, shift), n in votes.items():
            if n >= 3:
                best.setdefault(j, []).append((n, shift))
        for j, cand in sorted(best.items()):
            if any(fp_ber(a, arrs[j], s) <= FP_MAX_BER for _n, s in sorted(cand, reverse=True)[:3]):
                out.append((i, j))
    return out


def within_groups(groups):
    """Fingerprint candidates when groups already exist: indexes within the same group. Returns (items, near) like candidate_lists."""
    flat, near = [], []
    for g in groups:
        end = len(flat) + len(g)
        near.extend(range(k + 1, end) for k in range(len(flat), end))
        flat.extend(g)
    return flat, near


def merge_pairs(items, pairs):
    """Merge matching pairs into groups."""
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j in pairs:
        parent[find(j)] = find(i)
    comp = {}
    for i in range(len(items)):
        comp.setdefault(find(i), []).append(items[i])
    return sorted((_by_path(g) for g in comp.values() if len(g) > 1), key=lambda g: g[0]["path"].lower())


def make_group(by, items, rb_paths=None):
    """Result group. by: criteria the whole group satisfied, e.g. ("name", "dur", "fp")."""
    for it in items:
        it["rb"] = bool(rb_paths) and _norm_path(it["path"]) in rb_paths
    best = next(i for i, it in enumerate(items) if it is dup_pick_keep(items, rb_paths))
    return {"by": tuple(by), "items": items, "keep": [i == best for i in range(len(items))], "best": best}


def keep_best_all(groups):
    """Keep only the best file in each group."""
    for g in groups:
        g["keep"] = [i == g["best"] for i in range(len(g["items"]))]


def groups_without_keep(groups):
    """Numbers (from 1) of groups where everything is dropped."""
    return [n for n, g in enumerate(groups, 1) if not any(g["keep"])]


def dropped(groups):
    return [it for g in groups for it, k in zip(g["items"], g["keep"]) if not k]


def move_to_duplicates(path, folder):
    """Move the file into <folder>/_duplicates (keeping the structure), never overwrite. Returns the new path."""
    try:
        rel = os.path.relpath(path, folder)
    except ValueError:  # different drive
        rel = os.path.basename(path)
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        rel = os.path.basename(path)
    dst = os.path.join(folder, "_duplicates", rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    stem, ext = os.path.splitext(dst)
    n = 1
    tries = 0
    while True:
        try:
            if rename_unique(path, dst):
                return dst
        except PermissionError:  # player just closed, Windows may not have released the file yet
            tries += 1
            if tries >= 6:
                raise
            time.sleep(0.3)
            continue
        n += 1
        dst = f"{stem} ({n}){ext}"


def dup_pick_keep(group, rb_paths=None):
    """Pick the file to keep: in Rekordbox > lossless > higher bitrate > larger size > shorter path."""
    def score(it):
        inrb = bool(rb_paths) and _norm_path(it["path"]) in rb_paths
        return (inrb, it["ext"] in LOSSLESS, round(it["br"]), it["size"], -len(it["path"]))
    return max(group, key=score)


def settings_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "UltimateLibraryPlus", "settings.json")


def load_settings():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_settings(d):
    try:
        p = settings_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------- strings
STR = {
    "vi": {
        # UI
        "app_sub": "Thư viện bổ trợ cho Rekordbox: key Camelot, bỏ dấu, cover, tìm trùng, gắn playlist",
        "card_src": "Nguồn", "folder": "Thư mục nhạc", "xml": "Rekordbox XML",
        "ph_folder": "Chọn hoặc kéo thả thư mục nhạc vào đây",
        "ph_xml": "Chọn file rekordbox.xml (kéo thả cũng được)",
        "choose": "Chọn…",
        "dry": "Chạy thử", "dry_desc": "Chỉ liệt kê những gì sẽ thay đổi, không ghi gì vào file",
        "start": "Bắt đầu", "undo": "Hoàn tác", "noaccent": "Bỏ dấu", "cover": "Nhúng cover",
        "stop": "Dừng an toàn", "options": "Tùy chọn",
        "pick_folder": "Chọn thư mục nhạc", "pick_xml": "Chọn rekordbox.xml",
        "st_idle": "Sẵn sàng", "st_scan": "Đang quét thư mục…",
        "st_run": "{i}/{total} · {rate} file/s · còn {eta}",
        "st_stopping": "Đang dừng an toàn…", "st_done": "Hoàn tất", "st_stopped": "Đã dừng an toàn",
        "closing_wait": "Đang đợi các file đang ghi hoàn tất rồi sẽ đóng…",
        # options
        "sec_tag": "Ghi tag", "sec_cover": "Cover", "sec_na": "Bỏ dấu", "sec_perf": "Hiệu năng",
        "sec_ui": "Giao diện", "sec_audio": "Âm thanh", "o_audio_buffer": "Bộ đệm âm thanh (ms)",
        "o_audio_buffer_d": "Còn giật (Bluetooth) thì chọn lớn hơn. Nhỏ hơn thì bấm phát / tua ra tiếng nhanh hơn.",
        "play_cut": "Bài quá dài: chỉ nạp 30 phút đầu để phát.",
        "o_follow_audio": "Đổi đầu ra theo Windows",
        "o_follow_audio_d": "Đổi loa / tai nghe trong Windows thì app chuyển theo, không cần mở lại. Tắt: giữ thiết bị đang dùng.",
        "o_title": "Ghi key vào Title (metadata)",
        "o_title_d": "Thêm tiền tố \"5A - \" vào đầu Title của bài",
        "o_rename": "Đổi tên file",
        "o_rename_d": "Thêm key vào đầu tên file. Rekordbox sẽ mất link, cẩn thận",
        "o_strip_old": "Bỏ key cũ ở đầu tên",
        "o_strip_old_d": "Gỡ key dạng classic như D#m - , C# - , Am - trước khi ghi key mới (Title, và tên file nếu bật đổi tên). Key Camelot giữ nguyên. Tên bắt đầu bằng 'A - ' cũng bị coi là key, nên chạy thử trước",
        "o_cover": "Nhúng cover khi bấm Bắt đầu",
        "o_cover_d": "Nhúng cover (mp3, wav) cùng lúc với ghi Title",
        "o_cover_over": "Ghi đè cover có sẵn",
        "o_cover_over_d": "Tắt: chỉ nhúng cho bài chưa có cover. PNG đã nhúng vẫn tự đổi sang JPG",
        "o_cover_def": "Ảnh cover mặc định",
        "o_cover_def_d": "Dùng khi không có ảnh cùng tên bài hay cover.jpg / folder.jpg trong thư mục",
        "o_cover_none": "Chưa chọn", "o_cover_clear": "Bỏ",
        "o_na_start": "Bỏ dấu khi bấm Bắt đầu",
        "o_na_start_d": "Kiểm tra Title (và tên file nếu bật bên dưới), có dấu thì gỡ cùng lúc ghi key",
        "o_na_meta": "Bỏ dấu trong metadata (Title)",
        "o_na_meta_d": "Chỉ bỏ dấu chữ La-tinh, chữ Thái / Trung / Nhật / Hàn giữ nguyên",
        "o_na_name": "Bỏ dấu tên file",
        "o_na_name_d": "Rekordbox sẽ mất link, cẩn thận",
        "o_threads": "Số luồng", "o_threads_d": "HDD: 1–2, SSD: 4–8",
        "o_theme": "Chế độ màu", "o_accent": "Màu giao diện (Monet)",
        "o_accent_d": "Chọn màu, hoặc để app tự lấy theo hình nền Windows / cover bài đang phát",
        "accent_default": "Mặc định", "accent_violet": "Tím", "accent_pink": "Hồng", "accent_orange": "Cam",
        "accent_amber": "Vàng", "accent_teal": "Xanh ngọc", "accent_green": "Xanh lá",
        "accent_wallpaper": "Hình nền", "accent_cover": "Cover",
        "o_dark": "Tối", "o_light": "Sáng", "o_lang": "Ngôn ngữ",
        "o_close": "Đóng",
        # log
        "hdr_run": "=== BẮT ĐẦU ===", "hdr_undo": "=== HOÀN TÁC ===",
        "pl_header": "Playlist", "pl_chip_tip": "Bấm: thêm/bỏ bài · Kéo: đổi thứ tự · Chuột phải: quản lý",
        "pl_use_default": "Dùng thứ tự mặc định", "pl_mode_auto": "theo mặc định: {how}", "pl_mode_own": "thứ tự riêng",
        "opt_title": "Tuỳ chọn playlist", "opt_sort": "Thứ tự mặc định trong playlist",
        "opt_sort_none": "Thủ công (theo lúc thêm)", "opt_sort_name": "A→Z", "opt_sort_key": "Key", "opt_sort_bpm": "BPM",
        "opt_reset": "Bỏ mọi thứ tự riêng (tất cả theo mặc định)",
        "opt_prefix": "Chữ trước tên bài: {v}…", "opt_extra": "Từ khóa sau tên bài: {v}…", "opt_empty": "(trống)",
        "opt_ask_prefix": "Chữ thêm TRƯỚC tên bài khi tìm Google (để trống = không thêm):",
        "opt_ask_extra": "Từ khóa thêm SAU tên bài khi tìm Google (để trống = không thêm):",
        "opt_title_only": "Chỉ tìm tên bài (bỏ phần \" - tác giả\")", "opt_show_nums": "Hiện số playlist cạnh tên bài",
        "ctx_rename": "Đổi tên file…", "ctx_tags": "Sửa tag…", "ctx_open": "Mở thư mục chứa file",
        "ren_label": "Tên mới (giữ nguyên đuôi file):", "ren_exists": "Đã có file tên này trong thư mục.",
        "ren_rb": "Bài này đang có trong Rekordbox. Đổi tên file thì Rekordbox mất liên kết (phải Relocate). Vẫn đổi?",
        "file_missing": "Không thấy file:\n{path}", "file_err": "Không thực hiện được:\n{e}",
        "ren_done": "Đã đổi tên: {name}", "tags_done": "Đã lưu tag: {name}",
        "tags_title": "Sửa tag", "tags_save": "Lưu tag", "tags_bad": "Giá trị không hợp lệ: {field} (năm: 2026; BPM: 128 hoặc 128.5)",
        "tags_note": "Ghi thẳng vào file. Rekordbox cần Reload Tag mới thấy. File WAV: chỉ Title chắc chắn hiện trong Rekordbox.",
        "tg_title": "Title", "tg_artist": "Artist", "tg_album": "Album", "tg_genre": "Genre", "tg_year": "Năm",
        "tg_bpm": "BPM", "tg_key": "Key", "tg_comment": "Comment",
        "pl_view": "Xem / sắp xếp bài…", "pl_rename": "Đổi tên playlist…", "pl_delete": "Xóa playlist",
        "pl_exists": "Đã có playlist tên này.", "pl_title": "Playlist: {name}", "pl_count": "{n} bài · {missing} không thấy file",
        "pl_col_name": "Tên file", "pl_col_bpm": "BPM", "pl_col_key": "Key", "pl_col_dir": "Thư mục",
        "pl_by_name": "Xếp A→Z", "pl_by_key": "Xếp theo Key", "pl_by_bpm": "Xếp theo BPM", "pl_reverse": "Đảo ngược",
        "pl_up": "▲ Lên", "pl_down": "▼ Xuống", "pl_remove": "Bỏ khỏi playlist", "pl_save": "Lưu thứ tự",
        "pl_discard": "Đóng mà không lưu thay đổi thứ tự / bỏ bài?", "pl_missing": "(không thấy file) ",
        "pl_note": "Bấm \"Lưu thứ tự\" rồi \"Xuất playlist\": file xuất ra giữ đúng thứ tự này. Kéo thả để đổi vị trí; chuột phải để đổi tên / sửa tag.",
        "br_xml": "Rekordbox XML", "br_folder": "Thư mục máy", "br_pick": "Chọn thư mục…",
        "br_not_xml": "Chưa có trong Rekordbox XML",
        "br_cut": "Thư mục quá lớn, chỉ hiện {n} file đầu. Chọn thư mục nhỏ hơn.",
        "play_tip": "Phát / tạm dừng (Space)", "wave_busy": "Đang tính sóng…",
        "wave_fail": "Không tính được sóng (vẫn nghe được nếu máy phát được file)",
        "play_nofile": "Không thấy file: {path}", "play_err": "Không phát được: {e}",
        "play_lock": "Player tạm khóa trong lúc đang xử lý file.",
        "tag_all": "(Tất cả thư mục)", "tag_folders": "Thư mục", "tag_reload": "Nạp lại",
        "tag_recursive": "Gồm thư mục con",
        "tag_title_only": "Chỉ tìm tên bài (bỏ phần \" - tác giả\")",
        "tag_preview": "Sẽ tìm: {q}",
        "tag": "Gắn nhãn", "tag_title": "Gắn nhãn / Playlist",
        "tag_need_xml": "Cần chọn file rekordbox.xml (xuất từ Rekordbox) để nạp danh sách bài.",
        "tag_load_err": "Không đọc được XML: {e}",
        "tag_search_ph": "Tìm bài (gõ không dấu cũng được)…",
        "tag_only_new": "Chỉ hiện bài chưa vào playlist nào",
        "tag_extra": "Từ khóa thêm khi tìm", "tag_google": "Tìm Google (Ctrl+G)",
        "tag_copied": "Đã copy và mở Google: {q}",
        "tag_add": "+ Playlist", "tag_add_title": "Thêm playlist", "tag_add_ph": "Tên playlist (vd. VIET VUI 1):",
        "tag_del": "Xóa playlist", "tag_del_title": "Xóa playlist", "tag_del_pick": "Chọn playlist cần xóa:",
        "tag_del_confirm": "Xóa playlist \"{name}\" và danh sách bài trong đó? (Không ảnh hưởng Rekordbox)",
        "tag_export": "Xuất playlist",
        "tag_export_ok": "Đã xuất vào: {path}\nPlaylist: {playlists} | Lượt bài: {tracks} | File không còn trên máy (bỏ qua): {missing}\nTrong Rekordbox: chuột phải Playlists → Import Playlist, chọn từng file.",
        "tag_export_empty": "Chưa có playlist nào có bài để xuất.",
        "tag_export_err": "Không xuất được playlist: {e}",
        "exp_m3u8": "M3U8 (Import Playlist; nhập lại sẽ thành bản (1))",
        "exp_xml": "Rekordbox XML (để cập nhật lại playlist)",
        "exp_xml_ok": "Đã ghi: {path}\nPlaylist: {playlists} | Lượt bài: {tracks} | File không còn trên máy (bỏ qua): {missing}\n\nLần đầu: Rekordbox > Preferences > Advanced > Database > rekordbox xml, chọn đúng file này; View > Layout bật \"rekordbox xml\".\nMỗi lần cập nhật: bấm nút làm mới ở mục \"rekordbox xml\", chuột phải playlist > Import Playlist, nếu hỏi thay playlist trùng tên thì chọn OK.",
        "pl_merge": "Gộp với", "pl_merge_title": "Gộp playlist", "pl_merge_name": "Tên playlist sau khi gộp \"{a}\" và \"{b}\":",
        "pl_merge_keep": "Giữ lại playlist gốc \"{a}\" và \"{b}\"?\nYes: giữ · No: xóa (trừ tên được dùng cho bản gộp)", "exp_pick": "Định dạng:", "exp_dir": "Chọn thư mục lưu playlist",
        "exp_overwrite": "{n} file đã có sẽ bị ghi đè:\n{files}\nTiếp tục?",
        "tag_loading": "Đang nạp rekordbox.xml…",
        "tag_hint": "Phím 1–9: thêm/bỏ bài khỏi playlist · ↑↓: chọn bài · Space: phát/dừng · ←→: tua 10 giây · Ctrl+G: tìm Google · Chuột phải: đổi tên, sửa tag, quản lý playlist",
        "tag_none": "Chưa có playlist. Bấm \"+ Playlist\" để tạo.",
        "tag_count": "{shown}/{total} bài", "tag_sel": "Chọn một bài ở danh sách bên trái",
        "tag_info": "{bpm} BPM · {key}",
        "dups": "Tìm file trùng", "hdr_dups": "=== TÌM FILE TRÙNG ===", "sec_dup": "Tìm file trùng",
        "hdr_dups_apply": "=== CHUYỂN FILE TRÙNG ===",
        "dup_s1": "Tên file (bỏ dấu, hoa/thường, key, BPM, HD/Hai Pham)",
        "dup_s2": "Thời lượng (lệch không quá số giây bên dưới)", "dup_tol_lbl": "Sai số (giây)",
        "dup_s3": "Chữ ký âm thanh (fingerprint, chậm)",
        "dup_s2_note": "Bài phải đạt TẤT CẢ điều kiện đã tick mới tính là trùng. Muốn tìm cùng một bản thu khác tên: bỏ tick Tên file, tick Chữ ký âm thanh (khi không tick Thời lượng thì chỉ so các bài lệch tối đa 10 giây).",
        "dup_need": "Phải tick Tên file hoặc Chữ ký âm thanh (chỉ thời lượng thì quá nhiều bài khác nhau trùng nhau).",
        "dup_fp_ok": "Đã thấy fpcalc: {path}",
        "dup_fp_auto": "Chưa có fpcalc: app sẽ tự tải (khoảng 1,5 MB, cần mạng) khi bạn quét có so âm thanh.",
        "dup_fp_downloading": "Đang tải fpcalc từ GitHub (Chromaprint)…",
        "dup_fp_missing": "Chưa có fpcalc nên không so được âm thanh. Tải Chromaprint tại acoustid.org/chromaprint, giải nén, đặt fpcalc.exe cạnh file exe của app (hoặc thêm vào PATH) rồi mở lại hộp này.",
        "dup_scan_start": "Quét", "cancel": "Hủy",
        "dup_by_name": "Cùng tên: {n} nhóm", "dup_by_dur": "…và lệch không quá {tol}s: còn {n} nhóm",
        "dup_step3": "Lấy fingerprint {n} bài mới (có sẵn trong cache: {cached})…",
        "dup_cached": "Dùng lại thông tin trong cache: {n} file", "dup_by_fp": "Khớp âm thanh: {n} nhóm",
        "dup_partial": "Đã dừng: chỉ so các bài đã có fingerprint, kết quả chưa đầy đủ.",
        "dup_no_fpcalc": "Không có fpcalc nên không so được âm thanh. Bỏ tick Chữ ký âm thanh nếu chỉ muốn so tên / thời lượng.", "dup_none": "Không tìm thấy file trùng.",
        "summary_dups": "Trùng theo {by}: {n} nhóm | Lỗi: {error}",
        "summary_dups_apply": "Đã chuyển vào _duplicates: {moved} file | Lỗi: {error} | Chưa xử lý: {stopped}",
        "dup_moved_one": "[CHUYỂN] {src}  ->  {dst}", "dup_no_keep": "nhóm {n} không còn file Giữ nào trên đĩa, không chuyển",
        "dup_relocate": "Nhớ mở Rekordbox: dùng Relocate cho bài muốn giữ liên kết, hoặc xóa các bài mất liên kết (dấu !) khỏi Collection.",
        "dup_title": "Kết quả tìm file trùng", "dup_c_name": "tên", "dup_c_dur": "thời lượng", "dup_c_fp": "âm thanh",
        "dup_group": "Nhóm {n} · Trùng {by} · {count} file", "dup_spread": " · lệch {sec}s",
        "dup_col_keep": "Giữ/Bỏ", "dup_col_name": "Tên file", "dup_col_dir": "Thư mục", "dup_col_ext": "Định dạng",
        "dup_col_size": "Bitrate / Dung lượng", "dup_col_dur": "Thời lượng", "dup_col_date": "Ngày sửa",
        "dup_keep": "Giữ", "dup_drop": "Bỏ",
        "dup_total": "{groups} nhóm | Sẽ chuyển {n} file ({mb} MB) | Space: nghe/dừng · ←→: tua 10 giây · X: đổi Giữ/Bỏ · nhấp đúp: nghe từ đầu",
        "dup_all": "Chọn tất cả", "dup_unall": "Bỏ chọn tất cả",
        "dup_all_tip": "Tick mọi file = Giữ tất cả", "dup_unall_tip": "Bỏ tick mọi file = đánh dấu Bỏ, rồi tick lại bản muốn giữ",
        "dup_best_all": "Giữ tốt nhất cho tất cả",
        "dup_open": "Mở thư mục chứa file", "dup_apply": "Áp dụng", "dup_close": "Đóng",
        "dup_violate": "Mỗi nhóm phải còn ít nhất 1 file Giữ. Nhóm vi phạm: {groups}",
        "dup_nothing": "Chưa chọn file nào để Bỏ.",
        "dup_confirm": "Chuyển {n} file vào thư mục _duplicates? (không xóa hẳn)\nTrong đó {rb} file đang có trong Rekordbox sẽ mất liên kết.",
        "dup_discard": "Đóng bảng mà chưa áp dụng? Lần sau phải quét lại.",
        "hdr_na": "=== BỎ DẤU ===", "hdr_cover": "=== NHÚNG COVER ===", "dry_tag": " (chạy thử)",
        "no_folder": "Chưa chọn thư mục hợp lệ.",
        "no_xml": "Chưa chọn file rekordbox.xml, chỉ đọc key từ tag file.",
        "na_none": "Chưa chọn gì để bỏ dấu: hãy bật \"metadata\" hoặc \"tên file\" trong Tùy chọn.",
        "xml_ok": "Đã đọc {n} bài từ rekordbox.xml", "xml_err": "Lỗi đọc XML: {e}",
        "found": "Quét {dirs} thư mục, tìm thấy {total} file nhạc, dùng {n} luồng.",
        "legacy_note": "Lưu ý: {n} file có tag dùng bảng mã cũ (GBK/TIS-620...), đã giữ nguyên để không hỏng chữ → legacy_skipped.txt",
        "missing": "[THIẾU KEY] {fn}",
        "will_title": "[{key}] {fn}  (sẽ ghi vào Title)",
        "title_same": "[{key}] {fn}:  đã đúng, bỏ qua",
        "title_chg": "[{key}] {fn}:  {old}  ->  {new}", "empty": "(trống)",
        "will_rename": "   đổi tên -> {name}",
        "exists": "   ! không đổi tên: tên đã tồn tại",
        "undo_title": "Title: {old}  ->  {new}",
        "undo_skip": "   ! bỏ qua {fn}: {orig} đã tồn tại",
        "na_title": "Title: {old}  ->  {new}",
        "na_name": "Tên file: {old}  ->  {new}",
        "na_skip": "   ! bỏ qua đổi tên {fn}: {new} đã tồn tại",
        "na_legacy": "   ! bỏ qua {fn}: tag dùng bảng mã cũ, giữ nguyên để không làm hỏng chữ",
        "cover_ok": "[COVER] {fn}: đã nhúng {src}",
        "cover_will": "[COVER] {fn}: sẽ nhúng {src}",
        "cover_conv": "[COVER] {fn}: đã đổi cover PNG sang JPG",
        "cover_will_conv": "[COVER] {fn}: sẽ đổi cover PNG sang JPG",
        "cover_none": "[KHÔNG CÓ COVER] {fn}",
        "cover_unsup": "[COVER] {fn}: định dạng này chưa hỗ trợ nhúng cover",
        "err": "   ! lỗi {fn}: {e}",
        "err_hdr": "=== LỖI ({n}) ===",
        "err_more": "... và {n} lỗi khác",
        "err_saved": "Danh sách lỗi đầy đủ đã lưu vào errors.txt trong thư mục nhạc.",
        "stopping": "Đang dừng an toàn: file đang ghi sẽ được hoàn tất, file còn lại bỏ qua…",
        "head_stop": "Đã DỪNG AN TOÀN.", "head_done": "Xong.",
        "summary": "Thay đổi: {done} | Bỏ dấu: {accent} | Đã đúng: {same} | Thiếu key: {missing} | Không có cover: {nocover} | Lỗi: {error} | Chưa xử lý: {stopped}",
        "summary_na": "Thay đổi: {done} | Không cần đổi: {same} | Lỗi: {error} | Chưa xử lý: {stopped}",
        "summary_cover": "Thay đổi: {done} | Đã có cover: {same} | Không có cover: {nocover} | Lỗi: {error} | Chưa xử lý: {stopped}",
        "resume": "Các file còn lại chưa xử lý, chạy lại để làm tiếp (file đã xong tự bỏ qua).",
        "fatal": "Lỗi nghiêm trọng: {e}",
    },
    "en": {
        "app_sub": "Companion library for Rekordbox: Camelot keys, accents, covers, duplicates, playlists",
        "card_src": "Source", "folder": "Music folder", "xml": "Rekordbox XML",
        "ph_folder": "Choose or drop your music folder here",
        "ph_xml": "Choose rekordbox.xml (drag and drop works too)",
        "choose": "Browse…",
        "dry": "Dry run", "dry_desc": "Only lists what would change, writes nothing to your files",
        "start": "Start", "undo": "Undo", "noaccent": "Remove accents", "cover": "Embed cover",
        "stop": "Safe stop", "options": "Options",
        "pick_folder": "Choose music folder", "pick_xml": "Choose rekordbox.xml",
        "st_idle": "Ready", "st_scan": "Scanning folder…",
        "st_run": "{i}/{total} · {rate} files/s · {eta} left",
        "st_stopping": "Stopping safely…", "st_done": "Finished", "st_stopped": "Stopped safely",
        "closing_wait": "Waiting for files being written to finish, then closing…",
        "sec_tag": "Tags", "sec_cover": "Cover", "sec_na": "Accents", "sec_perf": "Performance",
        "sec_ui": "Appearance", "sec_audio": "Audio", "o_audio_buffer": "Audio buffer (ms)",
        "o_audio_buffer_d": "Pick a larger value if it stutters (Bluetooth). Smaller makes play / seek respond faster.",
        "play_cut": "Very long track: only the first 30 minutes are loaded for playback.",
        "o_follow_audio": "Follow the Windows output device",
        "o_follow_audio_d": "Switching speakers / headphones in Windows moves the app's audio too, no restart. Off: keep the current device.",
        "o_title": "Write key into Title (metadata)",
        "o_title_d": "Prefixes the track Title with \"5A - \"",
        "o_rename": "Rename files",
        "o_rename_d": "Prefixes the file name with the key. Rekordbox will lose the link, careful",
        "o_strip_old": "Remove old key prefix",
        "o_strip_old_d": "Strips classic-notation keys like D#m - , C# - , Am - before writing the new key (Title, and file name if renaming). Camelot keys are left as they are. A title starting with 'A - ' counts as a key too, so dry-run first",
        "o_cover": "Embed cover on Start",
        "o_cover_d": "Embeds cover art (mp3, wav) together with writing the Title",
        "o_cover_over": "Overwrite existing cover",
        "o_cover_over_d": "Off: only tracks without a cover. Embedded PNGs are still converted to JPG",
        "o_cover_def": "Default cover image",
        "o_cover_def_d": "Used when there is no image named like the track or cover.jpg / folder.jpg",
        "o_cover_none": "Not set", "o_cover_clear": "Clear",
        "o_na_start": "Remove accents on Start",
        "o_na_start_d": "Checks the Title (and file name if enabled below) and strips accents while writing the key",
        "o_na_meta": "Remove accents in metadata (Title)",
        "o_na_meta_d": "Only strips Latin accents, Thai / Chinese / Japanese / Korean text is untouched",
        "o_na_name": "Remove accents in file names",
        "o_na_name_d": "Rekordbox will lose the link, careful",
        "o_threads": "Threads", "o_threads_d": "HDD: 1–2, SSD: 4–8",
        "o_theme": "Color mode", "o_accent": "Theme color (Monet)",
        "o_accent_d": "Pick a color, or let the app follow your Windows wallpaper / the playing track's cover",
        "accent_default": "Default", "accent_violet": "Violet", "accent_pink": "Pink", "accent_orange": "Orange",
        "accent_amber": "Amber", "accent_teal": "Teal", "accent_green": "Green",
        "accent_wallpaper": "Wallpaper", "accent_cover": "Cover",
        "o_dark": "Dark", "o_light": "Light", "o_lang": "Language",
        "o_close": "Close",
        "hdr_run": "=== START ===", "hdr_undo": "=== UNDO ===",
        "pl_header": "Playlists", "pl_chip_tip": "Click: add/remove track · Drag: reorder · Right-click: manage",
        "pl_use_default": "Use the default order", "pl_mode_auto": "default order: {how}", "pl_mode_own": "custom order",
        "opt_title": "Playlist options", "opt_sort": "Default order inside playlists",
        "opt_sort_none": "Manual (as added)", "opt_sort_name": "A→Z", "opt_sort_key": "Key", "opt_sort_bpm": "BPM",
        "opt_reset": "Clear all custom orders (everything follows the default)",
        "opt_prefix": "Words before the title: {v}…", "opt_extra": "Keywords after the title: {v}…", "opt_empty": "(empty)",
        "opt_ask_prefix": "Words added BEFORE the title when searching Google (empty = none):",
        "opt_ask_extra": "Keywords added AFTER the title when searching Google (empty = none):",
        "opt_title_only": "Search the song title only (drop \" - artist\")", "opt_show_nums": "Show playlist numbers next to tracks",
        "ctx_rename": "Rename file…", "ctx_tags": "Edit tags…", "ctx_open": "Open containing folder",
        "ren_label": "New name (extension is kept):", "ren_exists": "A file with this name already exists in the folder.",
        "ren_rb": "This track is in Rekordbox. Renaming the file breaks the link (you will need to Relocate). Rename anyway?",
        "file_missing": "File not found:\n{path}", "file_err": "Could not complete:\n{e}",
        "ren_done": "Renamed: {name}", "tags_done": "Tags saved: {name}",
        "tags_title": "Edit tags", "tags_save": "Save tags", "tags_bad": "Invalid value: {field} (year: 2026; BPM: 128 or 128.5)",
        "tags_note": "Written directly into the file. Use Reload Tag in Rekordbox to see it. WAV files: only Title is sure to show in Rekordbox.",
        "tg_title": "Title", "tg_artist": "Artist", "tg_album": "Album", "tg_genre": "Genre", "tg_year": "Year",
        "tg_bpm": "BPM", "tg_key": "Key", "tg_comment": "Comment",
        "pl_view": "View / sort tracks…", "pl_rename": "Rename playlist…", "pl_delete": "Delete playlist",
        "pl_exists": "A playlist with this name already exists.", "pl_title": "Playlist: {name}", "pl_count": "{n} tracks · {missing} files not found",
        "pl_col_name": "File name", "pl_col_bpm": "BPM", "pl_col_key": "Key", "pl_col_dir": "Folder",
        "pl_by_name": "Sort A→Z", "pl_by_key": "Sort by key", "pl_by_bpm": "Sort by BPM", "pl_reverse": "Reverse",
        "pl_up": "▲ Up", "pl_down": "▼ Down", "pl_remove": "Remove from playlist", "pl_save": "Save order",
        "pl_discard": "Close without saving the new order / removals?", "pl_missing": "(file not found) ",
        "pl_note": "Press \"Save order\" then \"Export playlists\": the exported file keeps this order. Drag rows to move them; right-click to rename / edit tags.",
        "br_xml": "Rekordbox XML", "br_folder": "Computer folders", "br_pick": "Choose folder…",
        "br_not_xml": "Not in the Rekordbox XML",
        "br_cut": "Folder too large, showing the first {n} files. Pick a smaller folder.",
        "play_tip": "Play / pause (Space)", "wave_busy": "Building waveform…",
        "wave_fail": "No waveform for this file (playback still works if the file can be played)",
        "play_nofile": "File not found: {path}", "play_err": "Cannot play: {e}",
        "play_lock": "Player is locked while files are being processed.",
        "tag_all": "(All folders)", "tag_folders": "Folders", "tag_reload": "Reload",
        "tag_recursive": "Include subfolders",
        "tag_title_only": "Search the song title only (drop \" - artist\")",
        "tag_preview": "Will search: {q}",
        "tag": "Tag", "tag_title": "Tag / Playlists",
        "tag_need_xml": "Pick a rekordbox.xml (exported from Rekordbox) to load the track list.",
        "tag_load_err": "Could not read the XML: {e}",
        "tag_search_ph": "Search tracks (accents optional)…",
        "tag_only_new": "Only tracks not in any playlist",
        "tag_extra": "Extra search keywords", "tag_google": "Google it (Ctrl+G)",
        "tag_copied": "Copied and opened Google: {q}",
        "tag_add": "+ Playlist", "tag_add_title": "Add playlist", "tag_add_ph": "Playlist name (e.g. VIET VUI 1):",
        "tag_del": "Delete playlist", "tag_del_title": "Delete playlist", "tag_del_pick": "Pick the playlist to delete:",
        "tag_del_confirm": "Delete playlist \"{name}\" and its track list? (Rekordbox is not affected)",
        "tag_export": "Export playlists",
        "tag_export_ok": "Exported to: {path}\nPlaylists: {playlists} | Tracks: {tracks} | Files no longer on disk (skipped): {missing}\nIn Rekordbox: right-click Playlists → Import Playlist and pick each file.",
        "tag_export_empty": "No playlist with tracks to export yet.",
        "tag_export_err": "Could not export playlists: {e}",
        "exp_m3u8": "M3U8 (Import Playlist; importing again makes a (1) copy)",
        "exp_xml": "Rekordbox XML (to update playlists again)",
        "exp_xml_ok": "Written: {path}\nPlaylists: {playlists} | Tracks: {tracks} | Files no longer on disk (skipped): {missing}\n\nFirst time: Rekordbox > Preferences > Advanced > Database > rekordbox xml, pick this exact file; enable \"rekordbox xml\" under View > Layout.\nEach update: press refresh on the \"rekordbox xml\" tree, right-click the playlist > Import Playlist; if asked to replace the same-named playlist, choose OK.",
        "pl_merge": "Merge with", "pl_merge_title": "Merge playlists", "pl_merge_name": "Name of the playlist after merging \"{a}\" and \"{b}\":",
        "pl_merge_keep": "Keep the original playlists \"{a}\" and \"{b}\"?\nYes: keep · No: delete (except the name used for the result)",
        "exp_pick": "Format:", "exp_dir": "Choose where to save the playlists",
        "exp_overwrite": "{n} existing file(s) will be overwritten:\n{files}\nContinue?",
        "tag_loading": "Loading rekordbox.xml…",
        "tag_hint": "Keys 1–9: add/remove track from playlist · Up/Down: pick track · Space: play/pause · Left/Right: skip 10s · Ctrl+G: Google · Right-click: rename, edit tags, manage playlists",
        "tag_none": "No playlists yet. Click \"+ Playlist\" to create one.",
        "tag_count": "{shown}/{total} tracks", "tag_sel": "Pick a track from the list on the left",
        "tag_info": "{bpm} BPM · {key}",
        "dups": "Find duplicate files", "hdr_dups": "=== FIND DUPLICATE FILES ===", "sec_dup": "Duplicates",
        "hdr_dups_apply": "=== MOVE DUPLICATES ===",
        "dup_s1": "File name (ignores accents, case, key, BPM, HD/Hai Pham)",
        "dup_s2": "Duration (within the seconds below)", "dup_tol_lbl": "Tolerance (seconds)",
        "dup_s3": "Audio fingerprint (slow)",
        "dup_s2_note": "Tracks are duplicates only if they meet ALL ticked criteria. To find the same recording under different names: untick File name, tick Audio fingerprint (without Duration, only tracks up to 10s apart are compared).",
        "dup_need": "Tick File name or Audio fingerprint (duration alone matches far too many different tracks).",
        "dup_fp_ok": "fpcalc found: {path}",
        "dup_fp_auto": "fpcalc not found: the app downloads it (about 1.5 MB, needs internet) when you scan with audio matching.",
        "dup_fp_downloading": "Downloading fpcalc from GitHub (Chromaprint)…",
        "dup_fp_missing": "fpcalc not found, audio matching is off. Download Chromaprint from acoustid.org/chromaprint, unzip it, put fpcalc.exe next to the app exe (or add it to PATH) and reopen this box.",
        "dup_scan_start": "Scan", "cancel": "Cancel",
        "dup_by_name": "Same name: {n} groups", "dup_by_dur": "...and within {tol}s: {n} groups left",
        "dup_step3": "Fingerprinting {n} new tracks (cached: {cached})…",
        "dup_cached": "Reused cached info: {n} files", "dup_by_fp": "Audio match: {n} groups",
        "dup_partial": "Stopped: only tracks that already have a fingerprint were compared, results are incomplete.",
        "dup_no_fpcalc": "fpcalc is missing, audio cannot be compared. Untick Audio fingerprint to compare name / duration only.", "dup_none": "No duplicates found.",
        "summary_dups": "Duplicates by {by}: {n} groups | Errors: {error}",
        "summary_dups_apply": "Moved to _duplicates: {moved} files | Errors: {error} | Not processed: {stopped}",
        "dup_moved_one": "[MOVED] {src}  ->  {dst}", "dup_no_keep": "group {n} has no kept file left on disk, not moved",
        "dup_relocate": "In Rekordbox, use Relocate for tracks whose link you want to keep, or remove the missing (!) tracks from the Collection.",
        "dup_title": "Duplicate file results", "dup_c_name": "name", "dup_c_dur": "duration", "dup_c_fp": "audio",
        "dup_group": "Group {n} · Same {by} · {count} files", "dup_spread": " · {sec}s apart",
        "dup_col_keep": "Keep/Drop", "dup_col_name": "File name", "dup_col_dir": "Folder", "dup_col_ext": "Format",
        "dup_col_size": "Bitrate / Size", "dup_col_dur": "Length", "dup_col_date": "Modified",
        "dup_keep": "Keep", "dup_drop": "Drop",
        "dup_total": "{groups} groups | {n} files to move ({mb} MB) | Space: play/pause · Left/Right: skip 10s · X: toggle Keep/Drop · double-click: play from start",
        "dup_all": "Select all", "dup_unall": "Deselect all",
        "dup_all_tip": "Tick every file = keep all", "dup_unall_tip": "Untick every file = mark Drop, then tick the ones to keep",
        "dup_best_all": "Keep best in all",
        "dup_open": "Open containing folder", "dup_apply": "Apply", "dup_close": "Close",
        "dup_violate": "Every group needs at least one kept file. Groups to fix: {groups}",
        "dup_nothing": "No file is marked Drop.",
        "dup_confirm": "Move {n} files to the _duplicates folder? (nothing is deleted)\n{rb} of them are in Rekordbox and will lose their link.",
        "dup_discard": "Close without applying? You will need to scan again.",
        "hdr_na": "=== REMOVE ACCENTS ===", "hdr_cover": "=== EMBED COVER ===", "dry_tag": " (dry run)",
        "no_folder": "Please choose a valid folder.",
        "no_xml": "No rekordbox.xml selected, reading keys from file tags only.",
        "na_none": "Nothing selected: enable \"metadata\" or \"file names\" under Options first.",
        "xml_ok": "Read {n} tracks from rekordbox.xml", "xml_err": "Could not read XML: {e}",
        "found": "Scanned {dirs} folders, found {total} music files, using {n} threads.",
        "legacy_note": "Note: {n} files use a legacy tag encoding (GBK/TIS-620...) and were left untouched to avoid damaging the text → legacy_skipped.txt",
        "missing": "[NO KEY] {fn}",
        "will_title": "[{key}] {fn}  (will write to Title)",
        "title_same": "[{key}] {fn}:  already correct, skipped",
        "title_chg": "[{key}] {fn}:  {old}  ->  {new}", "empty": "(empty)",
        "will_rename": "   rename -> {name}",
        "exists": "   ! not renamed: name already exists",
        "undo_title": "Title: {old}  ->  {new}",
        "undo_skip": "   ! skipped {fn}: {orig} already exists",
        "na_title": "Title: {old}  ->  {new}",
        "na_name": "Filename: {old}  ->  {new}",
        "na_skip": "   ! skipped renaming {fn}: {new} already exists",
        "na_legacy": "   ! skipped {fn}: legacy tag encoding, left untouched to avoid damaging the text",
        "cover_ok": "[COVER] {fn}: embedded {src}",
        "cover_will": "[COVER] {fn}: will embed {src}",
        "cover_conv": "[COVER] {fn}: converted PNG cover to JPG",
        "cover_will_conv": "[COVER] {fn}: will convert PNG cover to JPG",
        "cover_none": "[NO COVER] {fn}",
        "cover_unsup": "[COVER] {fn}: this format does not support embedded cover yet",
        "err": "   ! error {fn}: {e}",
        "err_hdr": "=== ERRORS ({n}) ===",
        "err_more": "... and {n} more errors",
        "err_saved": "Full error list saved to errors.txt in the music folder.",
        "stopping": "Stopping safely: files being written will finish, the rest are skipped…",
        "head_stop": "STOPPED SAFELY.", "head_done": "Done.",
        "summary": "Changed: {done} | Accents removed: {accent} | Already OK: {same} | No key: {missing} | No cover: {nocover} | Errors: {error} | Not processed: {stopped}",
        "summary_na": "Changed: {done} | No change needed: {same} | Errors: {error} | Not processed: {stopped}",
        "summary_cover": "Changed: {done} | Already has cover: {same} | No cover: {nocover} | Errors: {error} | Not processed: {stopped}",
        "resume": "Remaining files were not processed. Run again to continue (finished files are skipped).",
        "fatal": "Fatal error: {e}",
    },
}


def tr(lang, _key, /, **kw):
    table = STR.get(lang) or STR["vi"]
    text = table.get(_key) or STR["vi"].get(_key, _key)
    return text.format(**kw) if kw else text


# ---------------------------------------------------------------- engine
class Engine:
    """Run one job (run / undo / noaccent / cover) over a whole folder, multithreaded.
    say(str) and progress(i, total) may be called from several threads."""

    def __init__(self, say, progress, stop_ev, lang="vi"):
        self._say = say
        self.progress = progress
        self.stop_ev = stop_ev
        self.lang = lang

    def t(self, _key, /, **kw):
        return tr(self.lang, _key, **kw)

    def say(self, msg):
        self._say(clean(msg))

    # ---- per file ----
    def guard(self, worker, path):
        if self.stop_ev.is_set():
            return "stopped", [], {}
        try:
            res = worker(path)
            return (res[0], res[1], res[2] if len(res) > 2 else {})
        except Exception as e:
            where = ""
            try:
                fr = traceback.extract_tb(e.__traceback__)[-1]
                where = f"{os.path.basename(fr.filename)}:{fr.lineno} {fr.name}"
            except Exception:
                pass
            detail = clean(f"{type(e).__name__}: {e}")
            return "error", [], {"err": (path, detail, where)}

    @staticmethod
    def _cover_opts(o):
        return {"overwrite": bool(o.get("cover_overwrite")), "default": o.get("cover_default") or None}

    def _cover_lines(self, r, fn, dry):
        st, src = r["cover"], r["cover_src"]
        if st == "embedded":
            return [self.t("cover_will" if dry else "cover_ok", fn=fn, src=src)]
        if st == "converted":
            return [self.t("cover_will_conv" if dry else "cover_conv", fn=fn)]
        if st == "nocover":
            return [self.t("cover_none", fn=fn)]
        if st == "unsupported":
            return [self.t("cover_unsup", fn=fn)]
        return []

    def work_run(self, p, rb, o):
        fn = os.path.basename(p)
        base, ext = os.path.splitext(fn)
        dry = o["dry"]
        want_key = o["do_title"] or o["do_rename"]
        key = None
        if want_key:
            key = key_from_xml(rb, p) if rb else None
            if not key:  # fallback: read from the file's tags
                key = to_camelot(read_key_from_tag(p))
        cover = self._cover_opts(o) if o.get("do_cover") else None
        strip_old = bool(o.get("strip_old"))
        na_start = bool(o.get("na_on_start"))
        strip_meta = na_start and bool(o.get("na_meta"))
        strip_name = na_start and bool(o.get("na_name"))
        lines, changed, miss, nocover, accent = [], False, False, False, False
        legacy = None
        if want_key and not key:
            lines.append(self.t("missing", fn=fn))
            miss = True
        if (o["do_title"] and key) or cover is not None:
            r = process_file(p, key if o["do_title"] else None, cover, dry=dry,
                             title_fn=no_accent if strip_meta else None, strip_old=strip_old)
            if r["legacy"]:
                legacy = (p, r.get("legacy_text", ""))
            accent = accent or bool(r["accent"])
            if r["title"]:
                old, new = r["title"]
                if dry:
                    lines.append(self.t("will_title", key=key, fn=fn))
                else:
                    lines.append(self.t("title_chg", key=key, fn=fn, old=old or self.t("empty"), new=new))
                changed = True
            elif r["title_same"]:
                lines.append(self.t("title_same", key=key, fn=fn))
            if r["cover"]:
                lines += self._cover_lines(r, fn, dry)
                if r["cover"] in ("embedded", "converted"):
                    changed = True
                elif r["cover"] == "nocover":
                    nocover = True
        if strip_meta and not (o["do_title"] and key):  # only strip accents from Title, do not write the key
            r2 = transform_titles(p, no_accent, dry=dry)
            if r2 and r2[0] == "changed":
                lines.append(self.t("na_title", old=r2[1] or self.t("empty"), new=r2[2]))
                changed = accent = True
            elif r2 and r2[0] == "legacy":
                legacy = (p, r2[1])
        newbase = no_accent(base) if strip_name else base
        if strip_old and o["do_rename"] and key and not PREFIX_RE.match(fn):
            newbase = strip_old_keys(newbase) or newbase  # only when adding a new key to the file name
        target, with_key = None, False
        if o["do_rename"] and key and not PREFIX_RE.match(fn):
            target, with_key = safe(f"{key} - {newbase}") + ext, True
        elif newbase != base:
            target = safe(newbase) + ext
        if target and target != fn:
            accent = accent or newbase != base
            new_path = os.path.join(os.path.dirname(p), target)
            if dry:
                taken = os.path.exists(new_path)
            else:
                taken = not rename_unique(p, new_path)
            if taken:
                lines.append(self.t("exists") if with_key else self.t("na_skip", fn=fn, new=target))
            else:
                if with_key:
                    if dry:
                        lines.append(self.t("will_rename", name=target))
                else:
                    lines.append(self.t("na_name", old=fn, new=target))
                changed = True
        extra = {"accent": 1 if accent else 0}
        if legacy:
            extra["legacy"] = legacy
        if changed:
            return "done", lines, extra
        if miss:
            return "missing", lines, extra
        return ("nocover" if nocover else "same"), lines, extra

    def work_cover(self, p, o):
        fn = os.path.basename(p)
        r = process_file(p, None, self._cover_opts(o), dry=o["dry"])
        lines = self._cover_lines(r, fn, o["dry"])
        st = r["cover"]
        if st in ("embedded", "converted"):
            return "done", lines
        return ("nocover" if st == "nocover" else "same"), lines

    def work_undo(self, p, o):
        fn = os.path.basename(p)
        dry = o["dry"]
        lines, changed = [], False
        r = strip_title(p, dry=dry)
        if r:
            lines.append(self.t("undo_title", old=r[0], new=r[1]))
            changed = True
        if PREFIX_RE.match(fn):
            orig = PREFIX_RE.sub("", fn, count=1)
            new_path = os.path.join(os.path.dirname(p), orig)
            if dry:
                lines.append(f"{fn}  ->  {orig}")
                changed = True
            elif not rename_unique(p, new_path):
                lines.append(self.t("undo_skip", fn=fn, orig=orig))
            else:
                lines.append(f"{fn}  ->  {orig}")
                changed = True
        return ("done" if changed else "same"), lines

    def work_noaccent(self, p, o):
        fn = os.path.basename(p)
        dry = o["dry"]
        lines, changed, legacy = [], False, None
        if o["na_meta"]:
            r = transform_titles(p, no_accent, dry=dry)
            if r and r[0] == "changed":
                lines.append(self.t("na_title", old=r[1] or self.t("empty"), new=r[2]))
                changed = True
            elif r and r[0] == "legacy":
                legacy = (p, r[1])
        if o["na_name"]:
            new_fn = safe(no_accent(fn))
            if new_fn != fn:
                new_path = os.path.join(os.path.dirname(p), new_fn)
                if dry:
                    if os.path.exists(new_path):
                        lines.append(self.t("na_skip", fn=fn, new=new_fn))
                    else:
                        lines.append(self.t("na_name", old=fn, new=new_fn))
                        changed = True
                elif not rename_unique(p, new_path):
                    lines.append(self.t("na_skip", fn=fn, new=new_fn))
                else:
                    lines.append(self.t("na_name", old=fn, new=new_fn))
                    changed = True
        extra = {"accent": 1 if changed else 0}
        if legacy:
            extra["legacy"] = legacy
        return ("done" if changed else "same"), lines, extra

    # ---- duplicate finder ----
    def _pool(self, worker, items, n, on_ok, errors, stats):
        """Run multithreaded for the duplicate finder; stops safely, errors are collected in errors."""
        total = len(items)
        self.progress(0, total)
        with ThreadPoolExecutor(max_workers=n) as ex:
            futs = {ex.submit(self.guard, worker, p): k for k, p in enumerate(items)}
            for i, fu in enumerate(as_completed(futs), 1):
                status, _lines, extra = fu.result()
                if status == "error":
                    stats["error"] += 1
                    errors.append(extra["err"])
                elif status == "stopped":
                    stats["stopped"] += 1
                else:
                    on_ok(futs[fu], extra)
                self.progress(i, total)

    def scan_dups(self, o, stats, errors):
        cache = DupCache(o.get("cache_path"))
        try:
            self._scan_dups(o, stats, errors, cache)
        finally:
            cache.close()

    def _scan_dups(self, o, stats, errors, cache):
        folder = o["folder"]
        use_name, use_dur, use_fp = bool(o.get("dup_name", True)), bool(o.get("dup_s2")), bool(o.get("dup_s3"))
        if not (use_name or use_fp):
            raise ValueError(self.t("dup_need"))
        by = [k for k, on in (("name", use_name), ("dur", use_dur), ("fp", use_fp)) if on]
        stats["by"] = by
        tol = max(0, min(10, int(o.get("dup_tol", 2))))
        rb_paths = None
        if o.get("xml"):
            try:
                rb_paths = load_xml_paths(o["xml"])
            except Exception as e:
                self.say(self.t("xml_err", e=e))
        files, ndirs, scan_errs = scan_music(folder, self.stop_ev)
        errors.extend(scan_errs)
        stats["error"] += len(scan_errs)
        self.say(self.t("found", total=len(files), dirs=ndirs, n=o["n"]))
        infos, hits = [], []

        def read(path):
            hit = cache.get_info(path)
            if hit:
                hits.append(1)
                return "same", [], {"info": make_info(path, *hit)}
            info = dup_info(path)
            cache.put_info(path, info["dur"], info["br"])
            return "same", [], {"info": info}

        self._pool(read, files, o["n"], lambda _k, x: infos.append(x["info"]), errors, stats)
        if hits:
            self.say(self.t("dup_cached", n=len(hits)))
        if self.stop_ev.is_set():  # incomplete reads would produce wrong groups
            return
        infos.sort(key=lambda x: x["path"].lower())  # result does not depend on thread ordering
        found = None
        if use_name:
            found = name_groups(infos)
            self.say(self.t("dup_by_name", n=len(found)))
            if use_dur:
                found = [g for group in found for g in duration_groups(group, tol)]
                self.say(self.t("dup_by_dur", n=len(found), tol=tol))
        if use_fp:
            if use_name:
                items, near = within_groups(found)
            else:
                items, near = candidate_lists(infos, tol if use_dur else STEP3_WINDOW)
            found = self._match_audio(o, stats, errors, cache, items, near)
            if found is None:  # no fpcalc: do not report results that miss a criterion
                return
            if use_dur:  # A~B~C chaining can exceed the tolerance: split again
                found = [g for group in found for g in duration_groups(group, tol)]
            self.say(self.t("dup_by_fp", n=len(found)))
        groups = [make_group(by, g, rb_paths) for g in found]
        if not groups:
            self.say(self.t("dup_none"))
        stats["groups"] = groups

    def _match_audio(self, o, stats, errors, cache, items, near):
        """Group candidates with the same audio. None if fpcalc is unavailable."""
        need = sorted({k for i, r in enumerate(near) if r for k in (i, *r)})
        if not need:
            return []
        fps = [None] * len(items)
        for k in need:
            fps[k] = cache.get_fp(items[k]["path"])
        todo = [k for k in need if fps[k] is None]
        if todo:
            exe = o.get("fpcalc") or find_fpcalc()
            if not exe and can_download_fpcalc():
                self.say(self.t("dup_fp_downloading"))
                try:
                    exe = download_fpcalc(self.stop_ev, self.progress)
                    if exe:
                        self.say(self.t("dup_fp_ok", path=exe))
                except Exception as e:
                    stats["error"] += 1
                    errors.append((FPCALC_URL, clean(f"{type(e).__name__}: {e}"), "fpcalc"))
            if not exe:
                if not self.stop_ev.is_set():
                    self.say(self.t("dup_no_fpcalc"))
                return None
            self.say(self.t("dup_step3", n=len(todo), cached=len(need) - len(todo)))

            def work(path):
                fp = fingerprint(path, exe, self.stop_ev)
                if fp is None:
                    return "stopped", []
                cache.put_fp(path, fp)
                return "same", [], {"fp": fp}

            self._pool(work, [items[k]["path"] for k in todo], o["n"],
                       lambda i, x: fps.__setitem__(todo[i], x["fp"]), errors, stats)
        stopped = self.stop_ev.is_set()
        if stopped:  # still compare what we have: results are correct but incomplete
            self.say(self.t("dup_partial"))
        pairs = audio_matches(fps, near, None if stopped else self.stop_ev, self.progress)
        return merge_pairs(items, pairs)

    def apply_dups(self, o, stats, errors):
        """Move 'Drop' files into _duplicates. A group with no 'Keep' file left on disk is skipped entirely."""
        folder, groups = o["folder"], o["groups"]
        total = len(dropped(groups))
        done = moved = 0
        self.progress(0, total)
        for n, g in enumerate(groups, 1):
            drop = [it for it, k in zip(g["items"], g["keep"]) if not k]
            if not drop:
                continue
            safe_keep = any(k and os.path.isfile(it["path"]) for it, k in zip(g["items"], g["keep"]))
            for it in drop:
                if self.stop_ev.is_set():
                    stats["stopped"] += 1
                    continue
                try:
                    if not safe_keep:
                        raise RuntimeError(self.t("dup_no_keep", n=n))
                    dst = move_to_duplicates(it["path"], folder)
                    moved += 1
                    self.say(self.t("dup_moved_one", src=it["path"], dst=os.path.relpath(dst, folder)))
                except Exception as e:
                    errors.append((it["path"], clean(f"{type(e).__name__}: {e}"), "dup_move"))
                    stats["error"] += 1
                done += 1
                self.progress(done, total)
        stats["moved"] = moved

    def run_dup_job(self, mode, o):
        stats = {"error": 0, "stopped": 0}
        errors = []
        try:
            clear_caches()
            self.say(self.t("hdr_dups" if mode == "dups" else "hdr_dups_apply"))
            self.progress(0, 0)
            (self.scan_dups if mode == "dups" else self.apply_dups)(o, stats, errors)
            head = self.t("head_stop" if self.stop_ev.is_set() else "head_done")
            if mode == "dups":
                label = " + ".join(self.t("dup_c_" + k) for k in stats.get("by", []))
                self.say(f"\n{head} " + self.t("summary_dups", error=stats["error"], by=label,
                                                n=len(stats.get("groups", []))))
            else:
                self.say(f"\n{head} " + self.t("summary_dups_apply", moved=stats.get("moved", 0), **{
                    k: stats[k] for k in ("error", "stopped")}))
                if stats.get("moved"):
                    self.say(self.t("dup_relocate"))
            if errors:
                self.report_errors(errors, o["folder"])
        except Exception as e:
            stats["fatal"] = str(e)
            self.say(self.t("fatal", e=e))
        return stats

    def report_errors(self, errors, folder):
        """Print all errors at the END of the log (for diagnosis), save the full list to errors.txt."""
        errors = sorted(errors)
        saved = False
        try:
            with open(os.path.join(folder, "errors.txt"), "w", encoding="utf-8") as f:
                for path, detail, where in errors:
                    f.write(f"{path}\n    {detail}" + (f"  [{where}]" if where else "") + "\n")
            saved = True
        except Exception:
            pass
        self.say("\n" + self.t("err_hdr", n=len(errors)))
        for path, detail, where in errors[:ERR_SHOW]:
            self.say(f"! {path}")
            self.say(f"    {detail}" + (f"  [{where}]" if where else ""))
        if len(errors) > ERR_SHOW:
            self.say(self.t("err_more", n=len(errors) - ERR_SHOW))
        if saved:
            self.say(self.t("err_saved"))

    # ---- the whole job ----
    def run_job(self, mode, o):
        if mode in ("dups", "dups_apply"):
            return self.run_dup_job(mode, o)
        stats = {"done": 0, "accent": 0, "same": 0, "missing": 0, "nocover": 0, "error": 0, "stopped": 0}
        missing, errors, legacy = [], [], []
        dry = o["dry"]
        tag = self.t("dry_tag") if dry else ""
        try:
            clear_caches()
            hdr = {"run": "hdr_run", "undo": "hdr_undo", "noaccent": "hdr_na", "cover": "hdr_cover"}[mode]
            self.say(self.t(hdr) + tag)
            self.progress(0, 0)
            rb = None
            if mode == "run" and (o["do_title"] or o["do_rename"]):
                if not o.get("xml"):
                    self.say(self.t("no_xml"))
                else:
                    try:
                        rb = load_rekordbox_xml(o["xml"])
                        self.say(self.t("xml_ok", n=len(rb[0])))
                    except Exception as e:
                        self.say(self.t("xml_err", e=e))
            files, ndirs, scan_errs = scan_music(o["folder"], self.stop_ev)
            errors.extend(scan_errs)
            stats["error"] += len(scan_errs)
            total = len(files)
            self.say(self.t("found", total=total, dirs=ndirs, n=o["n"]))
            self.progress(0, total)
            if mode == "run":
                worker = lambda p: self.work_run(p, rb, o)
            elif mode == "undo":
                worker = lambda p: self.work_undo(p, o)
            elif mode == "cover":
                worker = lambda p: self.work_cover(p, o)
            else:
                worker = lambda p: self.work_noaccent(p, o)
            with ThreadPoolExecutor(max_workers=o["n"]) as ex:
                futs = {ex.submit(self.guard, worker, p): p for p in files}
                for i, fu in enumerate(as_completed(futs), 1):
                    status, lines, extra = fu.result()
                    stats[status] += 1
                    stats["accent"] += extra.get("accent", 0)
                    if status == "missing":
                        missing.append(futs[fu])
                    if extra.get("err"):
                        errors.append(extra["err"])
                    if extra.get("legacy"):
                        legacy.append(extra["legacy"])
                    for ln in lines:
                        self.say(ln)
                    self.progress(i, total)
            if missing:
                try:
                    with open(os.path.join(o["folder"], "missing_key.txt"), "w", encoding="utf-8") as f:
                        f.write("\n".join(sorted(missing)))
                except Exception:
                    pass
            head = self.t("head_stop") if self.stop_ev.is_set() else self.t("head_done")
            sk = {"noaccent": "summary_na", "cover": "summary_cover"}.get(mode, "summary")
            self.say(f"\n{head}{tag} {self.t(sk, **stats)}")
            if stats["stopped"]:
                self.say(self.t("resume"))
            if legacy:
                self.say(self.t("legacy_note", n=len(legacy)))
                try:
                    with open(os.path.join(o["folder"], "legacy_skipped.txt"), "w", encoding="utf-8") as f:
                        for path, text in sorted(legacy):
                            f.write(f"{path}\n    {text!r}\n")
                except Exception:
                    pass
            if errors:
                self.report_errors(errors, o["folder"])
        except Exception as e:
            stats["fatal"] = str(e)
            self.say(self.t("fatal", e=e))
        return stats
