r"""kp_tag - quick tagging / playlists from rekordbox.xml (NEVER touches the Rekordbox database).

- load_tracks: read the track list from the COLLECTION of rekordbox.xml
- search_query / google_url: build a Google query from the file name
- TagStore: the app's own playlist store (JSON in %APPDATA%\UltimateLibraryPlus)
- export_playlists: export each playlist as an m3u8 / m3u / pls file for Import Playlist in Rekordbox
"""
import base64
import json
import os
import re
import string
import threading
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET

import kp_core as K
import kp_wave as W

FORMATS = ("xml", "m3u8", "m3u", "pls")
XML_NAME = "UltimateLibraryPlus.xml"   # separate XML file that Rekordbox reads under "rekordbox xml"
DEFAULT_EXTRA = "mood chủ đạo"
DEFAULT_PREFIX = "bài hát"             # words put before the track name when searching Google
SORTS = ("name", "key", "bpm")

_BPM_PREFIX = re.compile(r"^\s*\d{3}\s*-\s*")
_NOISE = re.compile(r"(?<!\w)(?:HD|Hai\s*Pham)(?!\w)", re.I)


def _loc_to_path(loc, nfc=True):
    p = urllib.parse.unquote(loc)
    p = re.sub(r"^file://localhost/", "", p, flags=re.I)
    p = re.sub(r"^file:///", "", p, flags=re.I)
    return unicodedata.normalize("NFC", p) if nfc else p


def make_track(path, tid="", bpm="", tonality=""):
    """key is always NFC-normalized, so tracks browsed from folders match the keys of tracks in the XML."""
    nfc = unicodedata.normalize("NFC", path)
    file = os.path.basename(nfc.replace("\\", "/"))
    stem = os.path.splitext(file)[0]
    return {"id": tid, "path": path, "key": K._norm_path(nfc), "file": file, "stem": stem,
            "bpm": bpm, "tonality": tonality, "search": (stem + " " + K.no_accent(stem)).lower()}


# ---------------------------------------------------------------- browse folders
def drives():
    if os.name == "nt":
        return [f"{c}:/" for c in string.ascii_uppercase if os.path.exists(f"{c}:/")]
    return ["/"]


def _hidden(name):
    return name.startswith((".", "$")) or name.lower() in K._SKIP_DIRS


def list_subdirs(path):
    """[(name, path)] of subfolders, sorted by name. Permission error -> []."""
    out = []
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if not _hidden(e.name) and e.is_dir(follow_symlinks=False):
                        out.append((e.name, e.path.replace("\\", "/")))
                except OSError:
                    pass
    except OSError:
        pass
    return sorted(out, key=lambda x: x[0].lower())


def list_audio(folder, recursive=False, limit=3000, max_dirs=3000):
    """(file_list, truncated). Limited so that picking a whole drive does not hang the app."""
    files, stack, seen = [], [folder], 0
    while stack:
        if seen >= max_dirs:
            return files, True
        d = stack.pop()
        seen += 1
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            continue
        sub = []
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if recursive and not _hidden(e.name):
                        sub.append(e.path.replace("\\", "/"))
                elif (not e.name.startswith("._") and os.path.splitext(e.name)[1].lower() in K.EXTS
                      and e.is_file()):
                    if len(files) >= limit:
                        return files, True
                    files.append(e.path.replace("\\", "/"))
            except OSError:
                pass
        stack.extend(reversed(sub))
    return files, False


def in_duplicates(path):
    """Track is inside a _duplicates folder (created by the app when moving duplicates)."""
    return "_duplicates" in path.replace("\\", "/").lower().split("/")[:-1]


def load_tracks(xml_path):
    """Tracks in COLLECTION: dict(id, path, key, file, stem, bpm, tonality, search).
    key = normalized path (used as the key for saving playlists, independent of TrackID)."""
    root = ET.parse(xml_path).getroot()
    coll = root.find("COLLECTION")
    out = []
    if coll is None:
        return out
    for t in coll.iter("TRACK"):
        loc = t.get("Location")
        if not loc:
            continue
        p = _loc_to_path(loc)
        if in_duplicates(p):
            continue
        out.append(make_track(p, t.get("TrackID", ""), t.get("AverageBpm", ""), t.get("Tonality", "")))
    out.sort(key=lambda x: x["stem"].lower())
    return out


def build_tree(tracks):
    """Folder tree from track paths. Returns the root node: dict(name, path, direct, children, total).
    The shared leading path (e.g. H:/VINAHOUSE) is collapsed into the root node name."""
    root = {"name": "", "path": "", "children": {}, "direct": []}
    for i, t in enumerate(tracks):
        parts = [x for x in t["path"].replace("\\", "/").split("/")[:-1] if x]
        node = root
        for part in parts:
            node = node["children"].setdefault(
                part, {"name": part, "path": (node["path"] + "/" + part).lstrip("/"), "children": {}, "direct": []})
        node["direct"].append(i)
    label = []
    node = root
    while len(node["children"]) == 1 and not node["direct"]:
        node = next(iter(node["children"].values()))
        label.append(node["name"])

    def finish(n):
        kids = [finish(c) for c in sorted(n["children"].values(), key=lambda c: c["name"].lower())]
        return {"name": n["name"], "path": n["path"], "direct": n["direct"], "children": kids,
                "total": len(n["direct"]) + sum(k["total"] for k in kids)}
    out = finish(node)
    out["name"] = "/".join(label) or out["name"]
    return out


def subtree_indices(node):
    out = list(node["direct"])
    for c in node["children"]:
        out += subtree_indices(c)
    return out


def folder_groups(tracks):
    """Group tracks by containing folder. Returns [dict(dir, label, idx)] sorted by name; label is the path
    without the shared prefix (to keep it short)."""
    by = {}
    for i, t in enumerate(tracks):
        d = t["path"].replace("\\", "/").rsplit("/", 1)[0] if "/" in t["path"].replace("\\", "/") else ""
        by.setdefault(d, []).append(i)
    parts = [d.split("/") for d in by]
    common = 0
    if len(parts) > 1:
        for cols in zip(*parts):
            if len(set(cols)) == 1:
                common += 1
            else:
                break
    out = []
    for d, idx in by.items():
        label = "/".join(d.split("/")[common:]) or (d.split("/")[-1] if d else "(?)")
        out.append({"dir": d, "label": label or d, "idx": idx})
    out.sort(key=lambda g: g["label"].lower())
    return out


def clean_name(stem):
    """Search name: drop leading key (5A - / D#m - ), BPM prefix '140 - ', 'HD' and 'Hai Pham'."""
    s = K.PREFIX_RE.sub("", stem, count=1)
    s = K.strip_old_keys(s)
    s = _BPM_PREFIX.sub("", s)
    s = _NOISE.sub(" ", s)
    s = s.replace("_", " ")
    return re.sub(r"\s+", " ", s).strip(" -")


def title_part(name):
    """'thiep hong sai ten - kcv' -> 'thiep hong sai ten' (drops the author part after ' - ').
    If the first part is only an abbreviation ('D.E - Em muon tu do'), take the second part."""
    segs = [s.strip() for s in re.split(r"\s+-\s+", name) if s.strip()]
    if len(segs) <= 1:
        return name
    first = segs[0]
    letters = re.sub(r"[\W_]+", "", first)
    if len(letters) <= 4 and (first.isupper() or "." in first):
        return segs[1]
    return first


def search_query(stem, extra="", title_only=True, prefix=""):
    name = clean_name(stem)
    if title_only:
        name = title_part(name)
    return " ".join(x.strip() for x in (prefix, name, extra) if x and x.strip())


def google_url(query):
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)


def store_path():
    return os.path.join(os.path.dirname(K.settings_path()), "playlists.json")


class TagStore:
    """The app's own playlists: name -> ORDERED track keys (dict key -> None). Auto-saved to JSON."""

    def __init__(self, path=None):
        self.path = path or store_path()
        self.lists = []
        self.members = {}
        self.paths = {}  # track key -> original path (keeps letter case) to write into playlists
        self.extra = DEFAULT_EXTRA
        self.title_only = True
        self.prefix = DEFAULT_PREFIX
        self.show_nums = True    # playlist numbers next to track names
        self.sort = ""           # default order: "" (manual) | name | key | bpm
        self.manual = set()      # manually ordered playlists: ignore the default order
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.lists = [str(x) for x in d.get("lists", [])]
            self.members = {n: dict.fromkeys(d.get("members", {}).get(n, [])) for n in self.lists}
            self.paths = dict(d.get("paths", {}))
            self.extra = str(d.get("extra", DEFAULT_EXTRA))
            self.title_only = bool(d.get("title_only", True))
            self.prefix = str(d.get("prefix", DEFAULT_PREFIX))
            self.show_nums = bool(d.get("show_nums", True))
            self.sort = d.get("sort") if d.get("sort") in SORTS else ""
            self.manual = set(d.get("manual", [])) & set(self.lists)
        except Exception:
            pass

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"lists": self.lists, "extra": self.extra, "title_only": self.title_only,
                           "prefix": self.prefix, "show_nums": self.show_nums, "sort": self.sort,
                           "manual": [n for n in self.lists if n in self.manual],
                           "paths": {k: v for k, v in self.paths.items() if self.in_any(k)},
                           "members": {n: list(self.members.get(n, ())) for n in self.lists}},
                          f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def add_list(self, name):
        name = re.sub(r"\s+", " ", (name or "")).strip()
        if not name or name in self.lists:
            return False
        self.lists.append(name)
        self.members[name] = {}
        return True

    def remove_list(self, name):
        if name in self.lists:
            self.lists.remove(name)
            self.members.pop(name, None)
            self.manual.discard(name)

    def rename_list(self, old, new):
        """Rename a playlist, keeping its position. False if the name is empty / already exists."""
        new = re.sub(r"\s+", " ", (new or "")).strip()
        if old not in self.lists or not new or new in self.lists:
            return False
        self.lists[self.lists.index(old)] = new
        self.members[new] = self.members.pop(old, {})
        if old in self.manual:
            self.manual.discard(old)
            self.manual.add(new)
        return True

    def set_order(self, name, keys, manual=None):
        """manual: True = keep this order, False = follow the default, None = unchanged."""
        if name not in self.lists:
            return
        self.members[name] = dict.fromkeys(keys)
        if manual:
            self.manual.add(name)
        elif manual is not None:
            self.manual.discard(name)

    def is_auto(self, name):
        """Whether the playlist follows the default order."""
        return bool(self.sort) and name not in self.manual

    def reorder_lists(self, names):
        """Reorder the playlists (drag and drop). Unknown names are ignored, missing ones stay at the end."""
        head = [n for n in dict.fromkeys(names) if n in self.lists]
        self.lists = head + [n for n in self.lists if n not in head]

    def merge(self, first, second, name, keep_sources=True):
        """Merge 2 playlists: tracks of `first`, then those of `second` not already present. The target is a new name
        or one of the 2 sources. False if invalid."""
        name = re.sub(r"\s+", " ", (name or "")).strip()
        if first == second or first not in self.lists or second not in self.lists:
            return False
        if not name or (name in self.lists and name not in (first, second)):
            return False
        keys = dict.fromkeys(list(self.members.get(first, ())) + list(self.members.get(second, ())))
        manual = first in self.manual or second in self.manual
        at = self.lists.index(first)
        if not keep_sources:
            for old in (first, second):
                if old != name:
                    self.lists.remove(old)
                    self.members.pop(old, None)
                    self.manual.discard(old)
        if name not in self.lists:
            self.lists.insert(min(at, len(self.lists)), name)
        self.members[name] = keys
        if manual:
            self.manual.add(name)
        return True

    def numbers(self, key):
        """Numbers (from 1) of the playlists containing this track."""
        return [i for i, n in enumerate(self.lists, 1) if key in self.members.get(n, ())]

    def rename_track(self, old_key, new_key, new_path):
        """File just renamed: replace the key in every playlist, keeping the order."""
        if not self.in_any(old_key):
            return
        if old_key != new_key:
            for name, m in self.members.items():
                if old_key in m:
                    self.members[name] = dict.fromkeys(new_key if k == old_key else k for k in m)
            self.paths.pop(old_key, None)
        self.paths[new_key] = new_path

    def has(self, name, key):
        return key in self.members.get(name, ())

    def in_any(self, key):
        return any(key in m for m in self.members.values())

    def count(self, name):
        return len(self.members.get(name, ()))

    def toggle(self, name, key, path=None):
        """Add / remove a track from the playlist. Returns True if the track was ADDED."""
        m = self.members.setdefault(name, {})
        if key in m:
            del m[key]
            return False
        m[key] = None  # newly added tracks go to the end of the playlist
        if path:
            self.paths[key] = path
        return True


def _xml_info(xml_path):
    """track key -> (original path in XML, seconds, artist, title). {} if no XML / unreadable."""
    out = {}
    try:
        coll = ET.parse(xml_path).getroot().find("COLLECTION")
        for t in coll.iter("TRACK"):
            loc = t.get("Location")
            if not loc:
                continue
            raw = _loc_to_path(loc, nfc=False)  # keep NFD/NFC as in the file name on disk
            try:
                sec = int(float(t.get("TotalTime") or -1))
            except ValueError:
                sec = -1
            out[K._norm_path(raw)] = (raw, sec, t.get("Artist", ""), t.get("Name", ""))
    except Exception:
        pass
    return out


def _file_info(path):
    """(seconds, artist, title) read from the file for tracks not yet in the XML."""
    stem = os.path.splitext(os.path.basename(path))[0]
    try:
        import mutagen
        f = mutagen.File(path, easy=True)
        sec = int(round(f.info.length))
        tags = f.tags or {}

        def first(k):
            try:
                return str((tags.get(k) or [""])[0])
            except Exception:
                return ""
        return sec, first("artist"), first("title") or stem
    except Exception:
        return -1, "", stem


def playlist_text(fmt, entries):
    """entries: [(path, seconds, artist, title)]. Modeled on files exported by Rekordbox."""
    def one(s):
        return re.sub(r"[\r\n]+", " ", s or "")

    def win(p):  # Windows drive / network paths use \
        return p.replace("/", "\\") if re.match(r"^([A-Za-z]:|//)", p) else p
    if fmt == "pls":
        lines = ["[playlist]"]
        for i, (p, sec, artist, title) in enumerate(entries, 1):
            name = f"{one(artist)} - {one(title)}" if artist else one(title)
            lines += [f"File{i}={win(p)}", f"Title{i}={name}", f"Length{i}={sec}"]
        lines += [f"NumberOfEntries={len(entries)}", "Version=2"]
    else:
        lines = ["#EXTM3U"]
        for p, sec, artist, title in entries:
            lines += [f"#EXTINF:{sec},{one(artist)} - {one(title)}", win(p)]
    return "\r\n".join(lines) + "\r\n"


def playlist_files(folder, store, fmt):
    """[(playlist_name, target_file)] for non-empty playlists; names that collide after sanitizing get (2), (3)..."""
    out, used = [], set()
    if fmt == "xml":  # one file containing everything
        return [("", os.path.join(folder, XML_NAME))] if any(store.members.get(n) for n in store.lists) else []
    for name in store.lists:
        if not store.members.get(name):
            continue
        base = stem = K.safe(name)
        n = 2
        while stem.lower() in used:
            stem, n = f"{base} ({n})", n + 1
        used.add(stem.lower())
        out.append((name, os.path.join(folder, f"{stem}.{fmt}")))
    return out


def _resolve_member(store, key, xml_path=None):
    """Actual file on disk for a playlist track, None if not found."""
    for cand in (xml_path, store.paths.get(key), key):
        real = W.resolve_path(cand) if cand else None
        if real:
            return real
    return None


# ---------------------------------------------------------------- view / sort playlists
def _bpm_value(raw):
    try:
        v = float(str(raw).replace(",", "."))
    except ValueError:
        return None
    return v if v > 0 else None


def playlist_rows(store, name, xml_map=None, edited=None):
    """[dict(key, path, name, missing, bpm, cam)] in playlist order. BPM / key taken from, in order:
    just edited in the app -> rekordbox.xml -> file tags -> "5A - " prefix in the file name."""
    out = []
    for k in store.members.get(name, ()):
        x = (xml_map or {}).get(k) or {}
        e = (edited or {}).get(k) or {}
        real = _resolve_member(store, k, x.get("path"))
        path = (real or x.get("path") or store.paths.get(k) or k).replace("\\", "/")
        stem = os.path.splitext(path.rsplit("/", 1)[-1])[0]
        bpm = _bpm_value(e.get("bpm") or x.get("bpm") or "")
        cam = K.to_camelot(e.get("key")) or K.to_camelot(x.get("tonality"))
        if real and (bpm is None or cam is None):
            try:
                tags = K.read_tags(real)
            except Exception:
                tags = {}
            bpm = bpm or _bpm_value(tags.get("bpm") or "")
            cam = cam or K.to_camelot(tags.get("key"))
        if cam is None and K.PREFIX_RE.match(stem):
            cam = K.to_camelot(stem.split(" - ", 1)[0])
        out.append({"key": k, "path": path, "name": stem, "missing": real is None, "bpm": bpm, "cam": cam})
    return out


def _name_order(row):
    s = K.no_accent(clean_name(row["name"]) or row["name"]).lower()
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p) for p in re.split(r"(\d+)", s) if p]


def sort_rows(rows, how):
    """how = name | key | bpm. Ascending; tracks missing key / BPM go last. Keys: 1A, 1B, 2A... 12B."""
    def key_order(r):
        c = r["cam"]
        return (c is None, int(c[:-1]) if c else 0, c[-1] if c else "")

    def bpm_order(r):
        return (r["bpm"] is None, r["bpm"] or 0)
    order = {"name": lambda r: _name_order(r),
             "key": lambda r: (key_order(r), bpm_order(r), _name_order(r)),
             "bpm": lambda r: (bpm_order(r), key_order(r), _name_order(r))}[how]
    return sorted(rows, key=order)


def move_rows(rows, picked, step):
    """Move the selected rows up (-1) / down (+1) one step. Returns (new rows, new selection)."""
    rows, picked = list(rows), set(picked)
    new = set()
    for i in sorted(picked, reverse=step > 0):
        j = i + step
        if 0 <= j < len(rows) and j not in new:
            rows[i], rows[j] = rows[j], rows[i]
            new.add(j)
        else:
            new.add(i)
    return rows, sorted(new)


def move_to(rows, picked, target):
    """Drop the dragged rows before row `target` (len(rows) = end). Returns (new rows, new selection)."""
    picked = sorted(set(picked))
    moving = [rows[i] for i in picked]
    rest = [r for i, r in enumerate(rows) if i not in picked]
    at = target - sum(i < target for i in picked)
    return rest[:at] + moving + rest[at:], list(range(at, at + len(moving)))


def ordered_keys(store, name, xml_map=None, edited=None):
    """Track keys in export order: the default order, or the saved order."""
    if not store.is_auto(name):
        return list(store.members.get(name, ()))
    rows = playlist_rows(store, name, xml_map, edited)
    return [r["key"] for r in sort_rows(rows, store.sort)]


# ---------------------------------------------------------------- rename files
def rename_file(path, new_stem):
    """Rename a file (keeping the extension), NEVER overwrite. Returns the new path (with /)."""
    real = W.resolve_path(path)
    if not real:
        raise FileNotFoundError(path)
    ext = os.path.splitext(real)[1]
    stem = new_stem.strip()
    if stem.lower().endswith(ext.lower()):  # the extension was typed too
        stem = stem[:-len(ext)].strip()
    if not stem:
        raise ValueError("empty name")
    dst = os.path.join(os.path.dirname(real), K.safe(stem) + ext)
    if dst != real:
        for attempt in range(6):
            try:
                if os.path.exists(dst) and os.path.samefile(real, dst):  # only letter case changes
                    os.rename(real, dst)
                elif not K.rename_unique(real, dst):
                    raise FileExistsError(dst)
                break
            except PermissionError:  # Windows has not released the file yet
                if attempt == 5:
                    raise
                time.sleep(0.2)
    return dst.replace("\\", "/")


def export_playlists(folder, store, fmt="m3u8", xml_path="", xml_map=None, edited=None):
    """Each playlist -> one file in `folder` (overwrites same name). Tracks missing on disk are skipped.
    Returns dict(playlists, tracks, missing)."""
    if fmt not in FORMATS:
        raise ValueError(f"unsupported format: {fmt}")
    info = _xml_info(xml_path) if xml_path and os.path.isfile(xml_path) else {}
    if store.sort and xml_map is None and xml_path and os.path.isfile(xml_path):
        try:
            xml_map = {t["key"]: t for t in load_tracks(xml_path)}
        except Exception:
            xml_map = {}
    if fmt == "xml":
        return _export_xml(folder, store, xml_path, xml_map, edited)
    n_pl = n_tr = 0
    missing = set()
    for name, dst in playlist_files(folder, store, fmt):
        entries = []
        for k in ordered_keys(store, name, xml_map, edited):
            x = info.get(k)
            real = _resolve_member(store, k, x[0] if x else None)
            if not real:
                missing.add(k)
                continue
            entries.append((real,) + (x[1:] if x else _file_info(real)))
        if not entries:
            continue
        with open(dst, "w", encoding="utf-8", newline="") as f:
            f.write(playlist_text(fmt, entries))
        n_pl += 1
        n_tr += len(entries)
    return {"playlists": n_pl, "tracks": n_tr, "missing": len(missing)}


_KINDS = {".mp3": "MP3 File", ".wav": "WAV File", ".flac": "FLAC File", ".m4a": "M4A File",
          ".aif": "AIFF File", ".aiff": "AIFF File"}


def _location(path):
    p = path.replace("\\", "/")
    return "file://localhost/" + urllib.parse.quote(p.lstrip("/") if not p.startswith("//") else p, safe="/:")


def _export_xml(folder, store, xml_path, xml_map, edited):
    """Write one Rekordbox-style XML file containing all playlists. Tracks present in the source XML are copied INTACT
    (including beatgrid / cues) so re-importing loses nothing. Never overwrites the source XML."""
    dst = os.path.join(folder, XML_NAME)
    if xml_path and os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(xml_path)):
        raise ValueError("the target file is the source XML, choose another folder")
    source, top = {}, 0
    if xml_path and os.path.isfile(xml_path):
        coll = ET.parse(xml_path).getroot().find("COLLECTION")  # on read errors, fail instead of writing a file without cues
        for t in (coll.iter("TRACK") if coll is not None else ()):
            if t.get("TrackID", "").isdigit():
                top = max(top, int(t.get("TrackID")))
            if t.get("Location"):
                source[K._norm_path(_loc_to_path(t.get("Location"), nfc=False))] = t
    root = ET.Element("DJ_PLAYLISTS", Version="1.0.0")
    ET.SubElement(root, "PRODUCT", Name="rekordbox", Version="6.0.0", Company="AlphaTheta")
    collection = ET.SubElement(root, "COLLECTION")
    node = ET.SubElement(ET.SubElement(root, "PLAYLISTS"), "NODE", Type="0", Name="ROOT")
    ids, missing, n_tr = {}, set(), 0
    for name in store.lists:
        members = []
        for k in ordered_keys(store, name, xml_map, edited):
            old = source.get(k)
            real = _resolve_member(store, k, _loc_to_path(old.get("Location"), nfc=False) if old is not None else None)
            if not real:
                missing.add(k)
                continue
            if k not in ids:
                if old is not None and old.get("TrackID"):
                    collection.append(old)
                    ids[k] = old.get("TrackID")
                else:
                    top += 1
                    ids[k] = str(top)
                    sec, artist, title = _file_info(real)
                    ET.SubElement(collection, "TRACK", TrackID=ids[k], Name=title, Artist=artist,
                                  Kind=_KINDS.get(os.path.splitext(real)[1].lower(), ""),
                                  TotalTime=str(max(sec, 0)), Location=_location(os.path.abspath(real)))
            members.append(ids[k])
        if members:
            pl = ET.SubElement(node, "NODE", Name=name, Type="1", KeyType="0", Entries=str(len(members)))
            for i in members:
                ET.SubElement(pl, "TRACK", Key=i)
            n_tr += len(members)
    collection.set("Entries", str(len(ids)))
    node.set("Count", str(len(node)))
    if len(node):
        ET.ElementTree(root).write(dst + ".tmp", encoding="UTF-8", xml_declaration=True)
        os.replace(dst + ".tmp", dst)
    return {"playlists": len(node), "tracks": n_tr, "missing": len(missing)}


# ---------------------------------------------------------------- cover images
def _front(pics):
    """Front cover (type 3) if present, otherwise the first image."""
    pics = [p for p in pics if getattr(p, "data", None)]
    return next((p.data for p in pics if getattr(p, "type", None) == 3), pics[0].data if pics else None)


def read_cover(path):
    """Bytes of the embedded cover, None if absent / unreadable."""
    try:
        import mutagen
        real = W.resolve_path(path)
        f = mutagen.File(real) if real else None
        if f is None:
            return None
        pics = getattr(f, "pictures", None)  # FLAC
        if pics:
            return _front(pics)
        tags = f.tags
        if not tags:
            return None
        if hasattr(tags, "getall"):  # ID3: mp3 / wav / aiff
            return _front(tags.getall("APIC"))
        covr = tags.get("covr")  # m4a
        if covr:
            return bytes(covr[0])
        blocks = tags.get("metadata_block_picture")  # ogg / opus
        if blocks:
            from mutagen.flac import Picture
            return _front([Picture(base64.b64decode(b)) for b in blocks])
    except Exception:
        pass
    return None


class CoverLoader:
    """One background thread reading covers. The newest request goes first (the row being looked at).
    on_data(path, bytes | None) is called FROM THE BACKGROUND THREAD."""
    LIMIT = 150  # when scrolling fast, drop old requests

    def __init__(self, on_data, read=read_cover):
        self.on_data, self.read = on_data, read
        self._cv = threading.Condition()
        self._queue = []
        self._pending = set()
        self._paused = self._busy = self._closed = False
        self._thread = None

    def request(self, path):
        with self._cv:
            if self._paused or self._closed or path in self._pending:
                return
            self._queue.append(path)
            self._pending.add(path)
            while len(self._queue) > self.LIMIT:
                self._pending.discard(self._queue.pop(0))
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, daemon=True)
                self._thread.start()
            self._cv.notify_all()

    def pause(self):
        """Stop reading and wait for the open file to close (before renaming / moving files)."""
        with self._cv:
            self._paused = True
            self._queue.clear()
            self._pending.clear()
            self._cv.wait_for(lambda: not self._busy, timeout=5)

    def resume(self):
        with self._cv:
            self._paused = False

    def close(self):
        self.pause()
        with self._cv:
            self._closed = True
            self._cv.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _loop(self):
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._closed or self._queue)
                if self._closed:
                    return
                path = self._queue.pop()
                self._busy = True
            data = None
            try:
                data = self.read(path)
            finally:
                with self._cv:
                    self._busy = False
                    keep = path in self._pending
                    self._pending.discard(path)
                    self._cv.notify_all()
            if keep:
                try:
                    self.on_data(path, data)
                except Exception:
                    pass
