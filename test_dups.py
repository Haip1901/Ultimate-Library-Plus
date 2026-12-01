"""Duplicate finder logic tests (run: python test_dups.py). PyQt6 not required."""
import ast
import hashlib
import io
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

try:
    import mutagen  # noqa: F401
except ImportError:  # mutagen not installed: stub it so kp_core can be imported
    class _M(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return type(name, (Exception,), {})
    for _n in ("mutagen", "mutagen.aiff", "mutagen.id3", "mutagen.mp4", "mutagen.wave"):
        sys.modules[_n] = _M(_n)

import kp_audio as A
import kp_core as K
import kp_tag as TG
import kp_theme as TH
import kp_wave as WV


def info(path, dur=300.0):
    stem = os.path.splitext(os.path.basename(path))[0]
    name, ver = K.dup_name(stem)
    return {"path": path, "name": name, "ver": ver, "dur": dur, "size": os.path.getsize(path) if os.path.exists(path) else 1,
            "ext": os.path.splitext(path)[1], "br": 320000.0, "mtime": 0.0}


def names(groups):
    return [sorted(os.path.basename(x["path"]) for x in g["items"]) for g in groups]


rnd = random.Random(1)


def noisy(fp, bits=2):
    return [x ^ sum(1 << rnd.randrange(12) for _ in range(bits)) for x in fp]


def new_fp(n=900):
    return [rnd.getrandbits(32) for _ in range(n)]


class Names(unittest.TestCase):
    def test_same_name(self):
        base = K.dup_name("Em Của Ngày Hôm Qua")
        for s in ("em cua ngay hom qua", "5A - Em Của Ngày Hôm Qua", "140 - EM CỦA NGÀY HÔM QUA HD",
                  "12B - 140 - Em Cua Ngay Hom Qua (HD) Hai Pham", "D#m - Em Của Ngày Hôm Qua_Hải Phạm",
                  "Em Của Ngày Hôm Qua (1)", "Em Của Ngày Hôm Qua - Copy"):
            self.assertEqual(K.dup_name(s), base, s)

    def test_versions_differ(self):
        keys = [K.dup_name(s) for s in ("Bai", "Bai v1", "Bai V2", "Bai ver3", "Bai ver 2 HD")]
        self.assertEqual(keys[2], keys[4])
        self.assertEqual(len(set(keys[:4])), 4)

    def test_versions_never_grouped(self):
        its = [info(f"/m/Bai v{v}.mp3") for v in (1, 2, 3)]
        self.assertEqual(K.name_groups(its), [])
        self.assertEqual(K.duration_groups(its, 10), [])
        flat, near = K.candidate_lists(its, 10)
        self.assertEqual(sum(map(len, near)), 0)


class Steps(unittest.TestCase):
    def test_within_groups(self):
        flat, near = K.within_groups([["a", "b", "c"], ["d", "e"]])
        self.assertEqual((flat, [list(r) for r in near]), (list("abcde"), [[1, 2], [2], [], [4], []]))

    def test_duration_no_chaining(self):
        its = [info(f"/m/{c}.mp3", d) for c, d in zip("abcdef", (100, 102, 104, 106, 200, 300))]
        got = K.duration_groups(its, 2)
        self.assertEqual([[x["dur"] for x in g] for g in got], [[100, 102], [104, 106]])
        self.assertEqual(len(K.duration_groups(its[:2], 0)), 0)

    def test_candidates_respect_tolerance(self):
        flat, near = K.candidate_lists([info("/m/a.mp3", 100), info("/m/b.mp3", 103), info("/m/c.mp3", 120)], 5)
        self.assertEqual([list(r) for r in near], [[1], [], []])

    def test_fingerprint_matching(self):
        a, b = new_fp(), new_fp()
        fps = [a, noisy(a), noisy(a)[30:] + new_fp(30), b]
        near = [range(i + 1, 4) for i in range(4)]
        pairs = K.audio_matches(fps, near)
        self.assertTrue({(0, 1), (0, 2)} <= set(pairs))
        self.assertFalse(any(3 in p for p in pairs))
        self.assertEqual(K.audio_matches(fps, [range(0)] * 4), [])  # not a candidate, so not compared
        self.assertEqual(K.audio_matches([a, None], [range(1, 2), range(0)]), [])


class Choices(unittest.TestCase):
    def groups(self):
        return [K.make_group(("name",), [info("/m/x.mp3"), info("/m/x.wav"), info("/n/x.mp3")]),
                K.make_group(("name", "dur"), [info("/m/p.mp3"), info("/m/q.wav")])]

    def test_defaults_and_validation(self):
        g = self.groups()
        self.assertEqual((g[0]["keep"], g[1]["keep"]), ([False, True, False], [False, True]))  # keeps the lossless file
        g[0]["keep"] = [False] * 3
        self.assertEqual(K.groups_without_keep(g), [1])
        K.keep_best_all(g)
        self.assertEqual(K.groups_without_keep(g), [])

    def test_prefer_rekordbox(self):
        g = K.make_group(("name",), [info("/m/x.mp3"), info("/m/x.wav")], {K._norm_path("/m/x.mp3")})
        self.assertEqual(g["keep"], [True, False])


class Job(unittest.TestCase):
    """Run whole jobs on real files in a temp folder; mutagen and fpcalc are faked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.no_cache = os.path.join(self.root, "a-file", "x.db")  # parent folder is a file -> run without cache
        open(os.path.join(self.root, "a-file"), "w").close()
        one, two = new_fp(), new_fp()
        # Songs: same name; copy c/ is longer, copy d/ has the same length but different audio
        self.dur = {"a/Song.mp3": 200, "b/Song.mp3": 201, "c/Song.mp3": 207, "d/Song.mp3": 200,
                    "a/Song v2.mp3": 200, "a/Alpha.mp3": 300, "b/Beta.mp3": 301, "b/Gamma.mp3": 302, "b/Far.mp3": 500}
        self.fp = {k: new_fp() for k in self.dur}
        self.fp.update({"a/Song.mp3": one, "b/Song.mp3": noisy(one), "c/Song.mp3": noisy(one), "a/Song v2.mp3": one,
                        "a/Alpha.mp3": two, "b/Beta.mp3": noisy(two)})
        for rel in self.dur:
            p = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w").close()
        self.asked = []
        self.old = K.dup_info, K.fingerprint
        self.rel = lambda p: os.path.relpath(p, self.root).replace(os.sep, "/")
        K.dup_info = lambda p: info(p, self.dur[self.rel(p)])

        def fake_fp(p, exe, stop=None):
            self.asked.append(self.rel(p))
            return self.fp[self.rel(p)]
        K.fingerprint = fake_fp
        self.log = []
        self.engine = K.Engine(self.log.append, lambda i, n: None, threading.Event())

    def tearDown(self):
        K.dup_info, K.fingerprint = self.old
        self.tmp.cleanup()

    def job(self, **kw):
        o = dict(folder=self.root, xml="", n=3, fpcalc="fake", dry=True, cache_path=self.no_cache, dup_tol=2)
        o.update(kw)
        s = self.engine.run_job("dups", o)
        self.assertNotIn("fatal", s)
        return s

    def found(self, **kw):
        s = self.job(**kw)
        self.assertEqual(s["error"], 0)
        return sorted(sorted(self.rel(x["path"]) for x in g["items"]) for g in s["groups"])

    def test_name(self):
        self.assertEqual(self.found(), [["a/Song.mp3", "b/Song.mp3", "c/Song.mp3", "d/Song.mp3"]])
        self.assertEqual(self.asked, [])

    def test_name_and_duration(self):
        self.assertEqual(self.found(dup_s2=True), [["a/Song.mp3", "b/Song.mp3", "d/Song.mp3"]])

    def test_name_and_fingerprint(self):
        self.assertEqual(self.found(dup_s3=True), [["a/Song.mp3", "b/Song.mp3", "c/Song.mp3"]])
        self.assertEqual(sorted(self.asked), ["a/Song.mp3", "b/Song.mp3", "c/Song.mp3", "d/Song.mp3"])

    def test_all_three(self):
        self.assertEqual(self.found(dup_s2=True, dup_s3=True), [["a/Song.mp3", "b/Song.mp3"]])
        self.assertEqual(sorted(self.asked), ["a/Song.mp3", "b/Song.mp3", "d/Song.mp3"])
        s = self.job(dup_s2=True, dup_s3=True)
        self.assertEqual(s["groups"][0]["by"], ("name", "dur", "fp"))

    def test_without_name(self):
        got = self.found(dup_name=False, dup_s3=True, dup_s2=True)
        self.assertEqual(got, [["a/Alpha.mp3", "b/Beta.mp3"], ["a/Song.mp3", "b/Song.mp3"]])  # v2 still separate
        self.assertEqual(len(self.found(dup_name=False, dup_s3=True)[1]), 3)  # duration not required

    def test_duration_alone_rejected(self):
        s = self.engine.run_job("dups", dict(folder=self.root, n=2, dup_name=False, dup_s2=True, dry=True,
                                             cache_path=self.no_cache))
        self.assertIn("fatal", s)
        self.assertNotIn("groups", s)

    def test_no_weaker_result_without_fpcalc(self):
        old = K.find_fpcalc, K.can_download_fpcalc, K.download_fpcalc

        def boom(*_a):
            raise OSError("mat mang")
        try:
            K.find_fpcalc, K.can_download_fpcalc = (lambda: None), (lambda: False)
            self.assertNotIn("groups", self.job(dup_s3=True, fpcalc=None))
            K.can_download_fpcalc, K.download_fpcalc = (lambda: True), boom
            s = self.job(dup_s3=True, fpcalc=None)
            self.assertEqual(("groups" in s, s["error"]), (False, 1))
        finally:
            K.find_fpcalc, K.can_download_fpcalc, K.download_fpcalc = old

    def test_stop_during_fingerprint_keeps_valid_part(self):
        real = K.fingerprint

        def stopping(p, exe, stop=None):
            if self.rel(p) == "c/Song.mp3":
                stop.set()
                return None
            return real(p, exe, stop)
        K.fingerprint = stopping
        s = self.job(dup_s3=True, n=1)
        self.assertEqual([self.rel(x["path"]) for x in s["groups"][0]["items"]], ["a/Song.mp3", "b/Song.mp3"])

    def test_cache(self):
        db = os.path.join(self.root, "cache", "dup.db")
        read = []
        fake_info = K.dup_info
        K.dup_info = lambda p: (read.append(p), fake_info(p))[1]
        first = self.found(dup_s3=True, cache_path=db)
        self.assertEqual((len(read), len(self.asked)), (9, 4))
        read.clear()
        self.asked.clear()
        again = self.found(dup_s3=True, cache_path=db, fpcalc=None)  # with a full cache fpcalc is not needed
        self.assertEqual((read, self.asked), ([], []))
        self.assertEqual(again, first)
        changed = os.path.join(self.root, "a", "Song.mp3")
        with open(changed, "w") as f:
            f.write("doi noi dung")
        self.found(dup_s3=True, cache_path=db)
        self.assertEqual((read, self.asked), ([changed], ["a/Song.mp3"]))

    def test_cache_corrupt_or_stopped(self):
        db = os.path.join(self.root, "dup.db")
        with open(db, "w") as f:
            f.write("khong phai sqlite" * 100)
        c = K.DupCache(db)
        f1 = os.path.join(self.root, "a", "Song.mp3")
        c.put_info(f1, 12.5, 1000)
        c.put_fp(f1, [0, 1, 0xFFFFFFFF])
        c.close()
        c = K.DupCache(db)
        self.assertEqual((c.get_info(f1), c.get_fp(f1)), ((12.5, 1000), [0, 1, 0xFFFFFFFF]))
        self.assertIsNone(c.get_info(f1 + ".khong-co"))
        c.close()

    def test_stop(self):
        self.engine.stop_ev.set()
        self.assertNotIn("groups", self.job())

    def apply(self, groups):
        return self.engine.run_job("dups_apply", dict(folder=self.root, groups=groups, n=2, dry=False))

    def test_apply_moves_not_deletes(self):
        g = self.job()["groups"]
        old = os.path.join(self.root, "_duplicates", "a")
        os.makedirs(old)
        for d in "bcd":
            os.makedirs(os.path.join(self.root, "_duplicates", d))
        for d in "abcd":  # a file with the same name already in _duplicates: must not overwrite
            with open(os.path.join(self.root, "_duplicates", d, "Song.mp3"), "w") as f:
                f.write("old")
        drop = K.dropped(g)
        s = self.apply(g)
        self.assertEqual((s["moved"], s["error"]), (3, 0))
        self.assertFalse(os.path.exists(drop[0]["path"]))
        sub = os.path.basename(os.path.dirname(drop[0]["path"]))
        self.assertTrue(os.path.exists(os.path.join(self.root, "_duplicates", sub, "Song (2).mp3")))
        self.assertEqual(len(self.job()["groups"]), 0)  # _duplicates is not rescanned

    def test_apply_never_empties_group(self):
        g = self.job()["groups"]
        g[0]["keep"] = [False] * 4
        s = self.apply(g)
        self.assertEqual((s["moved"], s["error"]), (0, 4))
        g[0]["keep"] = [True, False, False, False]
        os.remove(g[0]["items"][0]["path"])  # the 'Keep' file disappeared after the scan
        self.assertEqual(self.apply(g)["moved"], 0)
        self.assertTrue(os.path.exists(g[0]["items"][1]["path"]))
        self.assertIn("errors.txt", os.listdir(self.root))


class Download(unittest.TestCase):
    def run_with(self, data, sha, stop=None):
        class Resp(io.BytesIO):
            headers = {"Content-Length": str(len(data))}
        old = urllib.request.urlopen, K.FPCALC_SHA256, K.fpcalc_dir
        with tempfile.TemporaryDirectory() as d:
            urllib.request.urlopen = lambda *a, **k: Resp(data)
            K.FPCALC_SHA256, K.fpcalc_dir = sha, lambda: d
            try:
                path = K.download_fpcalc(stop)
                return path and open(path, "rb").read(), os.listdir(d)
            finally:
                urllib.request.urlopen, K.FPCALC_SHA256, K.fpcalc_dir = old

    def test_verify_and_extract(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("chromaprint/fpcalc.exe", b"MZ-test")
        data = b.getvalue()
        good = hashlib.sha256(data).hexdigest()
        self.assertEqual(self.run_with(data, good), (b"MZ-test", ["fpcalc.exe"]))
        with self.assertRaises(RuntimeError):
            self.run_with(data, "0" * 64)
        ev = threading.Event()
        ev.set()
        self.assertEqual(self.run_with(data, good, ev), (None, []))


class GuiStatic(unittest.TestCase):
    """No PyQt6 needed: catches self.xxx calls the class no longer defines (e.g. a deleted function)."""
    QT = set("""accept blockSignals close dataChanged devicePixelRatioF document findChildren font fontMetrics
        hasFocus height index isChecked isDown isEnabled isVisible model rect reject resize selectionModel
        rowAt rowCount rowHeight rowViewportPosition setDefaultDropAction setDragDropMode setDragDropOverwriteMode setDragEnabled setDown setDropIndicatorShown setState stopAutoScroll State parentWidget initStyleOption setAcceptDrops setCheckable setChecked setCursor setFixedHeight setFixedSize setFocusPolicy setFont setFormat
        setFrameShape setHorizontalScrollBarPolicy setMinimumHeight setMinimumSize setMinimumWidth setReadOnly
        moveToThread setWindowFlag setWindowTitle text toggled update verticalScrollBar width windowTitle""".split())

    def test_no_missing_attribute(self):
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "KeyPrefix.py")
        with open(src, encoding="utf-8") as f:
            classes = {c.name: c for c in ast.parse(f.read()).body if isinstance(c, ast.ClassDef)}

        def own(name):
            c = classes[name]
            out = {m.name for m in c.body if isinstance(m, ast.FunctionDef)}
            out |= {t.id for a in c.body if isinstance(a, ast.Assign) for t in a.targets if isinstance(t, ast.Name)}
            out |= {x.attr for x in ast.walk(c) if isinstance(x, ast.Attribute) and isinstance(x.ctx, ast.Store)
                    and getattr(x.value, "id", "") == "self"}
            for b in c.bases:
                if getattr(b, "id", "") in classes:
                    out |= own(b.id)
            return out
        missing = sorted({f"{n}.{x.attr}" for n, c in classes.items() for x in ast.walk(c)
                          if isinstance(x, ast.Attribute) and getattr(x.value, "id", "") == "self"
                          and x.attr not in own(n) | self.QT})
        self.assertEqual(missing, [])


def contrast(a, b):
    def lum(color):
        r, g, b_ = (TH._lin(v / 255) for v in TH.rgb(color))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class Playlists(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name.replace("\\", "/")
        self.store = TG.TagStore(os.path.join(self.root, "pl.json"))
        self.store.add_list("A")
        self.paths = []
        for n in ("10 zeta", "2 beta", "Álpha", "gamma"):
            p = f"{self.root}/{n}.mp3"
            open(p, "wb").close()
            self.paths.append(p)
            self.store.toggle("A", TG.make_track(p)["key"], p)

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        meta = {"10 zeta": ("2A", "128.00"), "2 beta": ("10A", "140.00"), "Álpha": ("2A", "100.00"), "gamma": ("", "")}
        xml = {}
        for p in self.paths:
            t = TG.make_track(p)
            key, bpm = meta.get(t["stem"], ("", ""))
            xml[t["key"]] = dict(t, tonality=key, bpm=bpm)
        old = K.read_tags
        K.read_tags = lambda _p: dict.fromkeys(K.TAG_FIELDS, "")
        try:
            return TG.playlist_rows(self.store, "A", xml)
        finally:
            K.read_tags = old

    def order(self, rows):
        return [r["name"] for r in rows]

    def test_sort(self):
        r = self.rows()
        self.assertEqual(self.order(r), ["10 zeta", "2 beta", "Álpha", "gamma"])  # insertion order
        self.assertEqual(self.order(TG.sort_rows(r, "name")), ["2 beta", "10 zeta", "Álpha", "gamma"])
        self.assertEqual(self.order(TG.sort_rows(r, "key")), ["Álpha", "10 zeta", "2 beta", "gamma"])
        self.assertEqual(self.order(TG.sort_rows(r, "bpm")), ["Álpha", "10 zeta", "2 beta", "gamma"])

    def test_move(self):
        self.assertEqual(TG.move_rows(list("abcd"), [1, 2], -1), (list("bcad"), [0, 1]))
        self.assertEqual(TG.move_rows(list("abcd"), [0, 1], -1), (list("abcd"), [0, 1]))
        self.assertEqual(TG.move_rows(list("abcd"), [2, 3], 1), (list("abcd"), [2, 3]))

    def test_order_saved_and_exported(self):
        keys = [r["key"] for r in TG.sort_rows(self.rows(), "bpm")]
        self.store.set_order("A", keys)
        self.store.save()
        again = TG.TagStore(self.store.path)
        self.assertEqual(list(again.members["A"]), keys)
        TG.export_playlists(self.root, again, "m3u8")
        with open(os.path.join(self.root, "A.m3u8"), encoding="utf-8") as f:
            got = [os.path.splitext(os.path.basename(x.replace("\\", "/")))[0]
                   for x in f.read().splitlines() if not x.startswith("#")]
        self.assertEqual(got, ["Álpha", "10 zeta", "2 beta", "gamma"])

    def test_rename_playlist_and_track(self):
        self.store.add_list("B")
        self.assertFalse(self.store.rename_list("A", "B"))
        self.assertFalse(self.store.rename_list("A", "  "))
        self.assertTrue(self.store.rename_list("A", "C"))
        self.assertEqual((self.store.lists, self.store.count("C")), (["C", "B"], 4))
        new = TG.rename_file(self.paths[1], "moi: ten.mp3")
        self.assertTrue(new.endswith("/moi_ ten.mp3") and os.path.exists(new))
        old = TG.make_track(self.paths[1])["key"]
        self.store.rename_track(old, TG.make_track(new)["key"], new)
        self.assertEqual(list(self.store.members["C"])[1], TG.make_track(new)["key"])
        self.assertFalse(self.store.has("C", old))
        with self.assertRaises(FileExistsError):  # no overwrite
            TG.rename_file(new, "gamma")
        with self.assertRaises(ValueError):
            TG.rename_file(new, "  ")

    def test_drag(self):
        self.assertEqual(TG.move_to(list("abcd"), [0], 4), (list("bcda"), [3]))
        self.assertEqual(TG.move_to(list("abcd"), [2, 3], 0), (list("cdab"), [0, 1]))
        self.assertEqual(TG.move_to(list("abcd"), [0, 2], 3), (list("bacd"), [1, 2]))
        self.assertEqual(TG.move_to(list("abcd"), [1], 2), (list("abcd"), [1]))

    def test_default_order_and_options(self):
        self.rows()  # just to be sure the data is usable
        old = K.read_tags
        K.read_tags = lambda p: dict.fromkeys(K.TAG_FIELDS, "") | {"bpm": str(len(os.path.basename(p)))}
        try:
            self.store.sort = "name"
            by_name = [TG.make_track(self.paths[i])["key"] for i in (1, 0, 2, 3)]
            self.assertEqual(TG.ordered_keys(self.store, "A"), by_name)
            own = list(self.store.members["A"])
            self.store.set_order("A", own, True)
            self.assertEqual(TG.ordered_keys(self.store, "A"), own)
        finally:
            K.read_tags = old
        self.store.add_list("B")
        self.store.rename_list("A", "C")
        self.store.reorder_lists(["B", "khong co"])
        self.assertEqual(self.store.numbers(own[0]), [2])
        self.store.prefix = ""
        self.store.save()
        again = TG.TagStore(self.store.path)
        self.assertEqual((again.lists, again.manual, again.sort, again.prefix), (["B", "C"], {"C"}, "name", ""))
        self.assertEqual(TG.search_query("Em Cua Toi - X", "mood", True, "bài hát"), "bài hát Em Cua Toi mood")
        self.assertEqual(TG.search_query("Em Cua Toi", "", True, ""), "Em Cua Toi")

    def test_merge(self):
        self.store.add_list("B")
        extra = TG.make_track(self.root + "/moi.mp3")["key"]
        self.store.set_order("B", [list(self.store.members["A"])[1], extra])
        a = list(self.store.members["A"])
        self.assertFalse(self.store.merge("A", "A", "x"))
        self.assertTrue(self.store.merge("A", "B", "AB"))
        self.assertEqual((self.store.lists, list(self.store.members["AB"])), (["AB", "A", "B"], a + [extra]))
        self.assertFalse(self.store.merge("A", "B", "AB"))  # name already taken
        self.assertTrue(self.store.merge("A", "B", "B", keep_sources=False))
        self.assertEqual((self.store.lists, list(self.store.members["B"])), (["AB", "B"], a + [extra]))

    def test_export_rekordbox_xml(self):
        src = os.path.join(self.root, "src.xml")
        with open(src, "w", encoding="utf-8") as f:
            f.write('<DJ_PLAYLISTS><COLLECTION><TRACK TrackID="7" Name="Giu" Location="%s">'
                    '<TEMPO Bpm="128"/><POSITION_MARK Start="1"/></TRACK></COLLECTION></DJ_PLAYLISTS>'
                    % ("file://localhost/" + urllib.parse.quote(self.paths[2], safe="/:")))
        out = os.path.join(self.root, "out")
        os.mkdir(out)
        r = TG.export_playlists(out, self.store, "xml", src)
        self.assertEqual(r, {"playlists": 1, "tracks": 4, "missing": 0})
        root = ET.parse(os.path.join(out, TG.XML_NAME)).getroot()
        tracks = {t.get("TrackID"): t for t in root.find("COLLECTION")}
        keys = [t.get("Key") for t in root.find("PLAYLISTS/NODE/NODE")]
        self.assertEqual(keys, ["8", "9", "7", "10"])
        self.assertEqual((tracks["7"].get("Name"), [c.tag for c in tracks["7"]]), ("Giu", ["TEMPO", "POSITION_MARK"]))
        self.assertEqual([os.path.basename(TG._loc_to_path(tracks[i].get("Location"))) for i in keys],
                         [os.path.basename(p) for p in self.paths])
        self.assertEqual(TG._location("H:\\Nhạc\\a b.mp3"), "file://localhost/H:/Nh%E1%BA%A1c/a%20b.mp3")
        with self.assertRaises(ValueError):  # source XML not overwritten
            TG.export_playlists(out, self.store, "xml", os.path.join(out, TG.XML_NAME))

    def test_xml_skips_duplicates(self):
        xml = os.path.join(self.root, "r.xml")
        with open(xml, "w", encoding="utf-8") as f:
            f.write('<DJ_PLAYLISTS><COLLECTION>'
                    '<TRACK Location="file://localhost/H:/m/a.mp3"/>'
                    '<TRACK Location="file://localhost/H:/m/_Duplicates/a.mp3"/>'
                    '<TRACK Location="file://localhost/H:/m/_duplicates.mp3"/></COLLECTION></DJ_PLAYLISTS>')
        self.assertEqual([t["file"] for t in TG.load_tracks(xml)], ["_duplicates.mp3", "a.mp3"])

    def test_tag_validation(self):
        self.assertIsNone(K.bad_tag({"year": "2026", "bpm": "128.5"}))
        self.assertIsNone(K.bad_tag({"year": "", "bpm": ""}))
        self.assertEqual(K.bad_tag({"year": "26"}), "year")
        self.assertEqual(K.bad_tag({"bpm": "nhanh"}), "bpm")


class Seeking(unittest.TestCase):
    """Run PlayerBar's seek logic with a fake player (no PyQt6 needed)."""

    def setUp(self):
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "KeyPrefix.py")
        with open(src, encoding="utf-8") as f:
            cls = next(n for n in ast.parse(f.read()).body if getattr(n, "name", "") == "PlayerBar")
        cls.bases = []
        want = {"seek_to", "skip", "_flush_seek", "_reset_seek", "_show_pos", "_update_pos"}
        cls.body = [m for m in cls.body if getattr(m, "name", "") in want]
        ns = {"fmt_time": str}
        exec(compile(ast.Module([cls], []), src, "exec"), ns)
        sent = self.sent = []

        class Player:
            pos = 10000
            position = lambda s: s.pos
            duration = lambda s: 100000
            play = lambda s: None

            def setPosition(s, t):
                s.pos = t
                sent.append(t)

        class Timer:
            on = False
            isActive = lambda s: s.on

            def start(s):
                s.on = True

            def stop(s):
                s.on = False
        p = self.bar = ns["PlayerBar"]()
        p.player, p._seek_timer = Player(), Timer()
        p.view = p.lbl_time = types.SimpleNamespace(set_pos=lambda f: None, setText=lambda s: None)
        p._ready = p._playing = lambda: True
        p._scrub, p._target, p._sent = None, 0, -1

    def test_click_seeks_once(self):
        self.bar.seek_to(0.5, False)
        self.bar.seek_to(0.5, True)
        self.assertEqual(self.sent, [50000])

    def test_drag_seeks_only_at_ends(self):
        for f in (0.2, 0.3, 0.4, 0.5):
            self.bar.seek_to(f, False)
        self.bar.seek_to(0.6, True)
        self.assertEqual(self.sent, [20000, 60000])
        self.assertIsNone(self.bar._scrub)

    def test_held_arrow_is_throttled(self):
        for _ in range(4):
            self.bar.skip(10)
        self.assertEqual(self.sent, [20000])
        self.bar._seek_timer.stop()  # 150 ms elapsed
        self.bar._flush_seek()
        self.assertEqual(self.sent, [20000, 50000])


class Audio(unittest.TestCase):
    """Real decoding with ffmpeg (mutagen is faked, so duration comes from the decoded data)."""

    def setUp(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not available")
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "a.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", self.path], check=True)
        self.e = A.Engine(48000)
        self.e.load(self.path)
        self.e.track.thread.join(timeout=30)

    def tearDown(self):
        self.e.load(None)
        self.tmp.cleanup()

    def test_silence_until_play_and_when_paused(self):
        self.assertEqual(self.e.read(400), bytes(400))
        self.e.play()
        self.assertTrue(any(self.e.read(4000)))
        self.e.pause()
        self.assertEqual(self.e.read(400), bytes(400))
        self.assertEqual(self.e.position(), self.e._ms(4000))

    def test_duration_seek_and_end(self):
        self.assertAlmostEqual(self.e.duration(), 2000, delta=5)
        self.e.seek(1500)
        self.e.play()
        data = self.e.read(48000 * 4)  # read 1s while only 0.5s remains
        self.assertEqual(len(data), 48000 * 4)
        self.assertFalse(self.e.playing())
        self.assertEqual(data[-400:], bytes(400))
        self.e.play()  # end of track: play from the start
        self.assertEqual(self.e.position(), 0)

    def test_buffered_audio_not_counted_and_unread(self):
        self.e.seek(1000)
        self.e.play()
        self.e.read(19200)  # 100 ms
        self.e.queued = 19200
        self.assertEqual(self.e.position(), 1000)
        self.e.queued = 0
        self.assertEqual(self.e.position(), 1100)
        self.e.unread(9600)
        self.assertEqual(self.e.position(), 1050)

    def test_wave_from_ram_while_decoding(self):
        got, ready = [], threading.Event()

        def on(token, data, seconds, final):
            if final:
                got.append((data, seconds))
                ready.set()
        old = WV.load_cache, WV.save_cache
        saved = []
        WV.load_cache, WV.save_cache = lambda p: None, lambda p, d: saved.append(len(d))
        s = WV.WaveService(on)
        try:
            self.e.load(self.path)
            s.request(1, self.path, (), self.e.track)  # called right while loading
            self.assertTrue(ready.wait(20))
            self.assertAlmostEqual(got[0][1], 2.0, delta=0.01)
            self.assertTrue(got[0][0] is not None and saved)
            gone = A.Track(self.path, 48000)
            gone.close()
            del saved[:]
            s.request(2, self.path, (), gone)  # abandoned midway: no cache
            s.cancel()
            self.assertEqual(saved, [])
        finally:
            s.close()
            WV.load_cache, WV.save_cache = old

    def test_limit_and_bad_file(self):
        t = A.Track(self.path, 48000, max_seconds=1)
        t.thread.join(timeout=30)
        self.assertEqual((t.size, t.cut, t.error), (192000, True, ""))
        bad = os.path.join(self.tmp.name, "hong.mp3")
        with open(bad, "wb") as f:
            f.write(b"khong phai nhac")
        self.e.load(bad)
        self.e.track.thread.join(timeout=30)
        self.assertTrue(self.e.error())

    def test_close_while_decoding_releases_file(self):
        for _ in range(20):
            self.e.load(self.path)
        track = self.e.track
        self.e.load(None)
        self.assertFalse(track.thread.is_alive())


class Monet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "KeyPrefix.py")
        with open(src, encoding="utf-8") as f:
            node = next(n for n in ast.parse(f.read()).body
                        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "PALETTES")
        cls.base = {k.value: {kw.arg: kw.value.value for kw in v.keywords}
                    for k, v in zip(node.value.keys, node.value.values)}

    def test_roundtrip(self):
        for color in ("#000000", "#ffffff", "#60cdff", "#e8710a", "#123456"):
            self.assertEqual(TH.from_oklch(*TH.to_oklch(*TH.rgb(color))), color)

    def test_default_unchanged(self):
        self.assertEqual(TH.palette(self.base["dark"], None, "dark"), self.base["dark"])

    def test_readable_for_any_seed(self):
        seeds = list(TH.PRESETS.values()) + [TH.from_oklch(0.65, 0.2, h) for h in range(0, 360, 10)]
        seeds += ["#000000", "#ffffff", "#808080", "#ff0000", "#00ff00", "#0000ff", "#ffff00"]
        for mode, base in self.base.items():
            for seed in seeds:
                c = TH.palette(base, seed, mode)
                self.assertEqual(set(c), set(base))
                self.assertGreaterEqual(contrast(c["accent"], c["on_accent"]), 4.5, (mode, seed))
                self.assertGreaterEqual(contrast(c["accent_hover"], c["on_accent"]), 4.0, (mode, seed))
                self.assertGreaterEqual(contrast(c["accent_press"], c["on_accent"]), 3.0, (mode, seed))
                self.assertGreaterEqual(contrast(c["accent"], c["field"]), 3.0, (mode, seed))  # highlighted selection frame
                for bg in ("bg", "card", "field"):
                    self.assertGreaterEqual(contrast(c["text"], c[bg]), 10, (mode, seed, bg))
                    self.assertGreaterEqual(contrast(c["text2"], c[bg]), 6, (mode, seed, bg))
                self.assertEqual([c[k] for k in ("ok", "warn", "err")], [base[k] for k in ("ok", "warn", "err")])

    def test_seed_from_image(self):
        pixels = [(20, 20, 20)] * 500 + [(200, 40, 40)] * 300 + [(40, 90, 200)] * 60
        r, g, b = TH.rgb(TH.seed_from_pixels(pixels))
        self.assertTrue(r > 150 and g < 80 and b < 80)
        self.assertIsNone(TH.seed_from_pixels([(10, 10, 10), (128, 128, 128), (250, 250, 250)] * 50))
        self.assertIsNone(TH.seed_from_pixels([]))

    def test_similar(self):
        self.assertTrue(TH.similar("#c82828", "#c32b2b"))
        self.assertFalse(TH.similar("#c82828", "#2828c8"))
        self.assertFalse(TH.similar("#c82828", None))


class Strings(unittest.TestCase):
    def test_accent_names(self):
        for choice in TH.CHOICES:
            self.assertIn("accent_" + choice, K.STR["vi"])

    def test_vi_en_sync(self):
        self.assertEqual(set(K.STR["vi"]), set(K.STR["en"]))


if __name__ == "__main__":
    unittest.main()
