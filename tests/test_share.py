"""Offline tests: a walk goes out as one file and into another project (pack, import), and the voice switch."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from unittest.mock import patch
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bundles
import codewalk
import walk_share

VOICE = codewalk.VOICES[1]
MP3 = b"ID3\x04" + bytes(200)
SVG = '<svg xmlns="http://www.w3.org/2000/svg"><text>A</text></svg>'


class Base(unittest.TestCase):
    def setUp(self):
        base = ROOT / "runs" / "share-unit"
        base.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name).resolve()
        self.author, self.cache = self.dir / "author", self.dir / "cache"
        walk = self.author / "walks" / "tour"
        (walk / "assets" / "svg").mkdir(parents=True); self.cache.mkdir()
        (self.author / "src").mkdir()
        (self.author / "src" / "a.py").write_bytes(b"def a():\n    return 1\n")
        (self.author / "LICENSE").write_text("the license\n")
        (self.author / "secret.txt").write_text("not in the walk\n")
        (walk / "assets" / "d1.puml").write_text("@startuml\n@enduml\n"); (walk / "assets" / "svg" / "d1.svg").write_text(SVG)
        self.raw = {"schema": "codewalk-script-v1", "id": "tour", "version": 5, "title": "The tour", "operator": {"task": "my private request"},
                    "project": {"name": "demo", "root": "../..", "checkout": "/home/someone/demo"}, "defaults": {"gapMs": 0},
                    "diagrams": {"d1": {"title": "One", "source": "assets/d1.puml", "svg": "assets/svg/d1.svg"}},
                    "chapters": [{"id": "c1", "title": "One", "items": [{"id": "i1", "title": "One", "phrases": [
                        {"id": "p1", "text": "First phrase", "diagram": "d1", "code": {"file": "src/a.py", "start": 1, "end": 2, "anchor": "def a"}},
                        {"id": "p2", "text": "Second phrase"}, {"id": "p3", "text": "First phrase"}]}]}]}
        self.script = walk / "tour.v5.walk.json"
        self.script.write_text(json.dumps(self.raw), encoding="utf-8")
        (walk / "changelog.jsonl").write_text('{"quote": "private"}\n')
        self.file = self.dir / "tour.codewalk.zip"
        for target, value in ((codewalk, self.cache),):
            p = patch.object(target, "CACHE", value); p.start(); self.addCleanup(p.stop)

    def record(self, *texts, voice=VOICE):
        for text in texts:
            mp3, meta = codewalk.clip_paths(text, voice)
            mp3.write_bytes(MP3); meta.write_text(json.dumps({"durationSec": 2.5, "text": text}))

    def project(self, name="listener", code=None):
        folder = self.dir / name
        folder.mkdir()
        if code is not None:
            (folder / "src").mkdir(); (folder / "src" / "a.py").write_bytes(code)
        return folder

    def files(self, folder):
        return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())

    def rewrite(self, change, name="bad.zip"):
        """A copy of the shared file after change(manifest, members); checksums are right again unless the change says not."""
        with zipfile.ZipFile(self.file) as z:
            manifest = json.loads(z.read("manifest.json")); members = {n: z.read(n) for n in z.namelist() if n != "manifest.json"}
        keep = change(manifest, members)
        if keep is not False:
            manifest["members"] = {n: {"sha256": bundles.digest(d), "bytes": len(d)} for n, d in members.items()}
        path = self.dir / name
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("manifest.json", json.dumps(manifest))
            for n, d in members.items():
                z.writestr(n, d)
        return path


    def link(self, at, to):
        """A folder link: a junction on Windows (needs no rights), a symbolic link elsewhere."""
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(to), str(at))
        else:
            at.symlink_to(to, target_is_directory=True)


class Share(Base):
    def test_with_code_and_recordings_it_plays_in_a_project_that_has_nothing(self):
        self.record("First phrase", "Second phrase")
        packed = walk_share.pack(self.script, self.file, voice=VOICE, audio=True, code=True)
        self.assertEqual((packed["status"], packed["audio"], packed["phrases"], packed["code"]), ("PASS", 2, 2, True))
        with zipfile.ZipFile(self.file) as z:
            everything = b"".join(z.read(n) for n in z.namelist())
            self.assertFalse([n for n in z.namelist() if "changelog" in n or "secret" in n])
        for private in (b"my private request", b"/home/someone", str(self.dir).encode(), b"not in the walk", b'"private"'):
            self.assertNotIn(private, everything)
        listener = self.project()
        self.assertEqual(walk_share.import_walk(self.file, listener, check=True)["folder"], "walks/tour")
        self.assertEqual(self.files(listener), []); self.assertFalse((listener / "walks").exists())
        result = walk_share.import_walk(self.file, listener)
        self.assertEqual((result["code"], result["audio"], result["already"], result["active"]), ("file", 2, False, []))
        self.assertEqual(self.files(listener), sorted(["walks/tour/LICENSES/LICENSE", "walks/tour/assets/d1.puml", "walks/tour/assets/svg/d1.svg", "walks/tour/audio/clips.json",
            "walks/tour/code/src/a.py", "walks/tour/tour.v5.walk.json"] + [f"walks/tour/audio/{codewalk.clip_key(t, VOICE)}.mp3" for t in ("First phrase", "Second phrase")]))
        loaded = codewalk.load_script(result["walk"])
        self.assertEqual(codewalk.validate(loaded, Path(result["walk"]).parent)["status"], "PASS")
        self.assertEqual(Path(loaded["project"]["root"]), listener / "walks" / "tour" / "code")
        again = walk_share.import_walk(self.file, listener)
        self.assertEqual((again["already"], again["walk"]), (True, result["walk"]))

    def test_the_listeners_own_project_is_used_when_its_files_are_the_same(self):
        walk_share.pack(self.script, self.file, code=True)
        listener = self.project(code=b"def a():\r\n    return 1\r\n")                   # Git's line endings on Windows
        result = walk_share.import_walk(self.file, listener)
        self.assertEqual((result["code"], result["different"]), ("project", []))
        self.assertFalse((listener / "walks" / "tour" / "code").exists())
        self.assertEqual(Path(codewalk.load_script(result["walk"])["project"]["root"]), listener)

    def test_without_the_code_the_project_must_have_it(self):
        walk_share.pack(self.script, self.file)
        empty = self.project("empty")
        with self.assertRaisesRegex(bundles.BundleError, "demo.*doesn't have src/a.py.*includes the code"):
            walk_share.import_walk(self.file, empty)
        self.assertEqual(list(empty.iterdir()), [])
        close = self.project("close", b"def a():\n    return 2\n")
        self.assertEqual(walk_share.import_walk(self.file, close)["different"], ["src/a.py"])
        far = self.project("far", b"gone\n")
        with self.assertRaisesRegex(bundles.BundleError, "changed too much"):
            walk_share.import_walk(self.file, far)
        self.assertEqual(sorted(p.name for p in far.iterdir()), ["src"])

    def test_a_project_below_the_git_folder_is_found_again(self):
        sub = self.author / "src"
        self.raw["project"]["root"] = "../../src"; self.raw["chapters"][0]["items"][0]["phrases"][0]["code"]["file"] = "a.py"
        self.script.write_text(json.dumps(self.raw))
        answers = {("rev-parse", "--show-toplevel"): str(self.author), ("rev-parse", "HEAD"): "a" * 40, ("remote", "get-url", "origin"): "https://me:token@example.com/o/demo.git"}
        with patch.object(bundles, "_git", side_effect=lambda root, *args: answers.get(args, "")):
            packed = walk_share.pack(self.script, self.file, sub)
        self.assertEqual((packed["repository"], packed["commit"]), ("https://example.com/o/demo.git", "a" * 40))
        result = walk_share.import_walk(self.file, self.project(code=b"def a():\n    return 1\n"))
        self.assertEqual(json.loads(Path(result["walk"]).read_text())["project"]["root"], "../../src")

    def test_another_version_gets_its_own_folder_and_nothing_is_overwritten(self):
        walk_share.pack(self.script, self.file, code=True)
        listener = self.project()
        first = Path(walk_share.import_walk(self.file, listener)["walk"]); before = first.read_bytes()
        self.raw["version"] = 6; self.raw["chapters"][0]["items"][0]["phrases"][1]["text"] = "Changed"
        self.script.write_text(json.dumps(self.raw))
        walk_share.pack(self.script, self.file, code=True, force=True)
        self.assertEqual(walk_share.import_walk(self.file, listener)["folder"], "walks/tour-v6")
        self.assertEqual(first.read_bytes(), before)
        with self.assertRaisesRegex(bundles.BundleError, "exists already"):
            walk_share.pack(self.script, self.file)

    def test_a_file_with_more_recordings_is_not_the_same_import(self):
        listener = self.project()
        walk_share.pack(self.script, self.file, code=True); walk_share.import_walk(self.file, listener)
        self.record("First phrase"); walk_share.pack(self.script, self.file, voice=VOICE, audio=True, code=True, force=True)
        self.assertFalse(walk_share.import_walk(self.file, listener)["already"])

    def test_the_plan_counts_and_writes_nothing_and_recordings_travel_on(self):
        self.record("First phrase")
        plan = walk_share.pack(self.script, voice=VOICE)
        self.assertEqual((plan["phrases"], plan["recorded"], plan["missingChars"], plan["codeFiles"], plan["licenses"]), (2, 1, len("Second phrase"), 1, ["LICENSE"]))
        self.assertFalse(self.file.exists())
        def make(text, voice, fresh=False):
            self.record(text, voice=voice); return codewalk.clip_paths(text, voice)[0], {"durationSec": 2.5}
        with patch.object(codewalk, "tts", side_effect=make) as made:
            self.assertEqual(walk_share.pack(self.script, self.file, voice=VOICE, audio=True, make_audio=True, code=True)["audio"], 2)
        made.assert_called_once_with("Second phrase", VOICE, fresh=False)
        with patch.object(codewalk, "tts", side_effect=make) as made:                   # recorded with a free key before: all again
            walk_share.pack(self.script, self.file, voice=VOICE, audio=True, new_audio=True, code=True, force=True)
        self.assertEqual([c.kwargs["fresh"] for c in made.call_args_list], [True, True])
        result = walk_share.import_walk(self.file, self.project())
        shutil.rmtree(self.cache); self.cache.mkdir()                                   # the listener has no clips of their own
        passed_on = walk_share.pack(result["walk"], self.dir / "again.zip", audio=True, code=True)
        self.assertEqual((passed_on["audio"], passed_on["voice"]), (2, VOICE))

    def test_hostile_and_damaged_files_are_refused_and_leave_nothing(self):
        self.record("First phrase", "Second phrase")
        walk_share.pack(self.script, self.file, voice=VOICE, audio=True, code=True)
        key = codewalk.clip_key("First phrase", VOICE); walk_name = "walk/tour.v5.walk.json"

        def in_walk(change):
            def apply(m, f):
                w = json.loads(f[walk_name]); change(w, m, f); f[walk_name] = json.dumps(w).encode()
            return apply

        def code_at(path):
            def change(w, m, f):
                w["chapters"][0]["items"][0]["phrases"][0]["code"]["file"] = path
                m["files"][0]["path"] = path; f["code/" + path] = f.pop("code/src/a.py")
            return in_walk(change)
        other = lambda w, m, f: w["chapters"][0]["items"][0]["phrases"][1].update(text="Other words")      # p1 and p3 share their text
        cases = {
            "path up": lambda m, f: f.update({"walk/assets/../../../evil.svg": SVG.encode()}), "absolute path": lambda m, f: f.update({"/evil.svg": b"x"}),
            "drive path": lambda m, f: f.update({"C:/evil.svg": b"x"}), "backslash": lambda m, f: f.update({"walk\\assets\\x.svg": b"x"}),
            "an extra file": lambda m, f: f.update({"walk/run.cmd": b"x"}), "an extra code file": lambda m, f: f.update({"code/extra.py": b"x"}),
            "an unused drawing": lambda m, f: f.update({"walk/assets/extra.svg": SVG.encode()}), "a program as a drawing": lambda m, f: f.update({"walk/assets/a.exe": b"x"}),
            "active SVG": lambda m, f: f.update({"walk/assets/svg/d1.svg": b'<svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>'}),
            "script in SVG": lambda m, f: f.update({"walk/assets/svg/d1.svg": b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>'}),
            **{f"SVG loads something {i}": (lambda body: lambda m, f: f.update({"walk/assets/svg/d1.svg": b'<svg xmlns="http://www.w3.org/2000/svg">' + body + b"</svg>"}))(body) for i, body in enumerate((
                b"<style>@import url(https://example.invalid/x.css)</style>", b"<style>a{fill:url( 'https://example.invalid/x')}</style>", b"<style>a{fill:u\\72l(//example.invalid/x)}</style>",
                b'<rect style="background:url(//example.invalid/x)"/>', b'<rect fill="url(https://example.invalid/x#a)"/>'))},
            "a web page as a recording": lambda m, f: f.update({f"walk/audio/{key}.mp3": b"<html>"}), "a recording of other words": in_walk(other),
            "git folder": code_at(".git/hooks/post-checkout"), "git folder, short name": code_at("GIT~1/config"), "code path up": code_at("../../../src/a.py"), "Windows device": code_at("aux.py"),
            "wrong checksum": lambda m, f: f.update({"code/src/a.py": b"other"}) or False, "a file too few": lambda m, f: f.pop("walk/assets/d1.puml") and False,
            "another walk inside": in_walk(lambda w, m, f: w.update(title="Other")), "walk with no chapters": in_walk(lambda w, m, f: w.pop("chapters")),
            "walk is no object": lambda m, f: f.update({walk_name: b"[]"}), "walk is not JSON": lambda m, f: f.update({walk_name: b"{"}), "newer format": lambda m, f: m.update(format="codewalk-bundle-v9"),
            "old format": lambda m, f: m.update(format="codewalk-bundle-v1"), "walk name up": lambda m, f: m["walk"].update(file="../x.walk.json"), "no member list": lambda m, f: m.update(members=[]) or False,
            "nonsense numbers": lambda m, f: m["walk"].update(version="5"), "clip as text": lambda m, f: m["audio"]["clips"].update({key: "2"}), "odd voice": lambda m, f: m["audio"].update(voice="../x"),
            "not a list": lambda m, f: m.update(files={"a": 1})}
        listener = self.project()
        for name, change in cases.items():
            with self.subTest(name):
                with self.assertRaises(bundles.BundleError):
                    walk_share.import_walk(self.rewrite(change), listener)
                self.assertEqual(list(listener.iterdir()), [])
        (self.dir / "text.zip").write_text("hello")
        link = self.dir / "link.zip"
        with zipfile.ZipFile(self.file) as z, zipfile.ZipFile(link, "w") as out:
            for item in z.infolist():
                if item.filename == "walk/assets/d1.puml":
                    item.external_attr = 0o120777 << 16
                out.writestr(item, z.read(item.filename))
        for path in (self.dir / "text.zip", link, self.dir / "none.zip", self.dir):
            with self.subTest(path.name), self.assertRaises(bundles.BundleError):
                walk_share.import_walk(path, listener)
        self.assertEqual(list(listener.iterdir()), [])
        with patch.object(walk_share, "MAX_FILE", 100), self.assertRaises(bundles.BundleError):
            walk_share.import_walk(self.file, listener)

    def test_a_linked_walks_folder_is_refused(self):
        walk_share.pack(self.script, self.file, code=True)
        listener, elsewhere = self.project(), self.project("elsewhere")
        self.link(listener / "walks", elsewhere)
        with self.assertRaisesRegex(bundles.BundleError, "link"):
            walk_share.import_walk(self.file, listener)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_the_walks_own_root_can_not_lead_out_of_the_project(self):
        walk_share.pack(self.script, self.file)
        def change(m, f):
            m["project"]["root"] = "../../../author"
            w = json.loads(f["walk/tour.v5.walk.json"]); w["project"]["root"] = str(self.author); f["walk/tour.v5.walk.json"] = json.dumps(w).encode()
        with self.assertRaisesRegex(bundles.BundleError, "doesn't have src/a.py"):
            walk_share.import_walk(self.rewrite(change), self.project())

    def test_code_behind_a_link_is_not_the_projects(self):
        """Review SHARE-01: a junction in the project, named by the file's hint, let a walk read outside the project."""
        walk_share.pack(self.script, self.file)
        listener, outside = self.project(), self.dir / "outside"
        (outside / "sub" / "src").mkdir(parents=True)
        for code in (b"def a():\n    return 1\n", b"def a():\n    return 'secret'\n"):
            (outside / "sub" / "src" / "a.py").write_bytes(code)
            if not (listener / "link").exists():
                self.link(listener / "link", outside)
            with self.assertRaisesRegex(bundles.BundleError, "doesn't have src/a.py"):
                walk_share.import_walk(self.rewrite(lambda m, f: m["project"].update(root="../../link/sub")), listener)
            self.assertFalse((listener / "walks").exists())

    def test_the_file_that_was_agreed_to_is_the_one_imported(self):
        walk_share.pack(self.script, self.file, code=True); listener = self.project()
        agreed = walk_share.import_walk(self.file, listener, check=True)["sha256"]
        self.raw["title"] = "Another"; self.script.write_text(json.dumps(self.raw))
        walk_share.pack(self.script, self.file, code=True, force=True)
        with self.assertRaisesRegex(bundles.BundleError, "^The file has changed"):
            walk_share.import_walk(self.file, listener, expect=agreed)
        self.assertEqual(list(listener.iterdir()), [])
        again = walk_share.import_walk(self.file, listener, check=True)["sha256"]
        self.assertEqual(walk_share.import_walk(self.file, listener, expect=again)["title"], "Another")

    def test_only_what_the_listener_hears_and_sees_goes_into_the_file(self):
        self.raw.update(author="SECRET me", notes=["SECRET"], questions=[{"q": "SECRET"}]); self.raw["project"]["obtain"] = "ask SECRET"
        self.raw["defaults"]["prompt"] = self.raw["diagrams"]["d1"]["draft"] = "SECRET"
        chapter = self.raw["chapters"][0]; chapter["note"] = chapter["items"][0]["note"] = "SECRET"
        phrase = chapter["items"][0]["phrases"][0]
        phrase.update(claimId="SECRET", review={"a": "SECRET"}, pauseAfter=True, action={"kind": "run", "where": "here", "do": "build", "status": "planned", "log": "SECRET"})
        phrase["code"]["comment"] = "SECRET"
        self.script.write_text(json.dumps(self.raw)); walk_share.pack(self.script, self.file, code=True)
        with zipfile.ZipFile(self.file) as z:
            self.assertEqual([n for n in z.namelist() if b"SECRET" in z.read(n)], [])
        got = json.loads(Path(walk_share.import_walk(self.file, self.project())["walk"]).read_text())["chapters"][0]["items"][0]["phrases"][0]
        self.assertEqual((got["pauseAfter"], got["action"]["do"], got["code"]["anchor"], got["diagram"]), (True, "build", "def a", "d1"))

    def test_the_same_walk_with_another_drawing_or_code_is_not_the_same_import(self):
        listener = self.project(); walk_share.pack(self.script, self.file, code=True); walk_share.import_walk(self.file, listener)
        self.assertTrue(walk_share.import_walk(self.file, listener)["already"])
        (self.script.parent / "assets" / "svg" / "d1.svg").write_text(SVG.replace(">A<", ">B<")); walk_share.pack(self.script, self.file, code=True, force=True)
        second = walk_share.import_walk(self.file, listener)
        self.assertEqual((second["already"], second["folder"]), (False, "walks/tour-v5"))
        (self.author / "src" / "a.py").write_bytes(b"def a():\n    return 2\n"); walk_share.pack(self.script, self.file, code=True, force=True)
        third = walk_share.import_walk(self.file, listener)
        self.assertEqual((third["already"], third["folder"]), (False, "walks/tour-v5-2"))
        self.assertTrue(walk_share.import_walk(self.file, listener)["already"])

    def test_what_a_killed_import_left_is_removed_later(self):
        walk_share.pack(self.script, self.file, code=True); listener = self.project()
        old, new, other = (listener / "walks" / n for n in (".codewalk-import-0123456789ab", ".codewalk-import-ba9876543210", ".codewalk-import-mine"))
        for d in (old, new, other):
            d.mkdir(parents=True); (d / "x.txt").write_text("x")
        for d in (old, other):
            os.utime(d, (time.time() - 7200,) * 2)
        walk_share.import_walk(self.file, listener, check=True)
        self.assertEqual((old.exists(), new.exists(), other.exists()), (True, True, True))     # a look deletes nothing
        walk_share.import_walk(self.file, listener)
        self.assertEqual((old.exists(), new.exists(), other.exists()), (False, True, True))

    def test_a_file_that_appears_during_the_export_is_kept(self):
        real = walk_share._check_manifest                                                     # the last step before the file gets its name
        def then_someone_writes(manifest):
            real(manifest); self.file.write_text("someone else's")
        with mock.patch.object(walk_share, "_check_manifest", then_someone_writes), self.assertRaisesRegex(bundles.BundleError, "exists already"):
            walk_share.pack(self.script, self.file, code=True)
        self.assertEqual(self.file.read_text(), "someone else's")
        self.assertEqual([p.name for p in self.file.parent.glob("*.part")] + [p.name for p in self.file.parent.glob(".*.part")], [])
        with mock.patch.object(walk_share.os, "replace", side_effect=OSError("no")), self.assertRaises(OSError):
            self.file.unlink(); walk_share.pack(self.script, self.file, code=True)
        self.assertFalse(self.file.exists())                                                  # no empty file is left either

    def test_files_that_something_acts_on(self):
        for path in ("CLAUDE.md", "docs/Agents.MD", ".mcp.json", ".github/workflows/x.yml", "a/.cursor/rules.md", "build.gradle.kts", "x/deploy.SH", "Dockerfile"):
            self.assertTrue(walk_share.is_active(path), path)
        for path in ("notes/example.md", "src/Main.java", "docs/claude-notes.md", "a.b/c.txt"):
            self.assertFalse(walk_share.is_active(path), path)

    def test_a_walk_at_the_projects_root_travels(self):
        self.raw["project"]["root"] = "."; script = self.author / "top.walk.json"; script.write_text(json.dumps(self.raw))
        shutil.copytree(self.script.parent / "assets", self.author / "assets")
        walk_share.pack(script, self.file, code=True)
        self.assertEqual(walk_share.import_walk(self.file, self.project())["code"], "file")

    def test_a_diagram_with_links_says_so(self):
        (self.script.parent / "assets" / "svg" / "d1.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><a xlink:href="https://example.com"><text>A</text></a></svg>')
        with self.assertRaisesRegex(bundles.BundleError, "diagram d1 can't go into the file"):
            walk_share.pack(self.script, self.file)

    def test_build_and_agent_files_are_named(self):
        (self.author / "CLAUDE.md").write_text("def a\nx\n"); (self.author / ".air").mkdir(); (self.author / ".air" / "w.md").write_text("x\n")
        phrases = self.raw["chapters"][0]["items"][0]["phrases"]
        phrases[1]["code"] = {"file": "CLAUDE.md", "start": 1}; phrases[2]["code"] = {"file": ".air/w.md", "start": 1}
        self.script.write_text(json.dumps(self.raw)); walk_share.pack(self.script, self.file, code=True)
        self.assertEqual(walk_share.import_walk(self.file, self.project())["active"], [".air/w.md", "CLAUDE.md"])

    def test_odd_names_become_plain_folders(self):
        for ident, folder in (("My walk: v1/..", "My-walk-v1"), ("con", "walk-con"), ("../..", "walk"), ("Обзор", "walk"), ("a" * 300, "a" * 80)):
            self.assertEqual(walk_share.folder_name(ident), folder)

    def test_command_line_answers_in_json_also_when_it_fails(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(codewalk.main(["pack", "--script", str(self.script), "--out", str(self.file), "--with-code"]), 0)
            self.assertEqual(codewalk.main(["import", "--file", str(self.file), "--project", str(self.project())]), 0)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(codewalk.main(["import", "--file", str(self.script), "--project", str(self.dir)]), 1)
        self.assertEqual(json.loads(out.getvalue())["status"], "FAIL")


class Sound(Base):
    def player(self, azure, script=None):
        self.azure = patch.object(codewalk.consent, "decision", return_value=azure); self.azure.start(); self.addCleanup(self.azure.stop)
        run = self.dir / "run"; run.mkdir()
        player = codewalk.Player(codewalk.load_script(script or self.script), run, VOICE, 1, False, Path(script or self.script))
        player.positions_dir = self.dir / "positions"
        player.started = []; player.async_start = lambda idx, source, at=0.0, role="walk": player.started.append((idx, role))
        self.addCleanup(player.trace_f.close)
        return player

    def test_off_sends_nothing_to_azure_and_on_says_the_phrase_again(self):
        self.record("First phrase"); player = self.player(True)
        with patch.object(codewalk, "tts", wraps=codewalk.tts) as tts:
            player.start_phrase(0, "test")
            self.assertTrue(player.last_phrase["audio"])
            self.assertEqual(player.command("sound", {"value": "off"}, "test"), {"ok": True, "sound": False})
            self.assertEqual((player.status, player.caption_token, player.last_phrase["audio"]), ("playing", player.token, None))
            calls = tts.call_count
            player.start_phrase(1, "test")                           # no clip and no key: it would fail if it asked Azure
            self.assertEqual((tts.call_count, player.status, player.last_phrase["audio"]), (calls, "playing", None))
            self.assertFalse(player.snapshot()["sound"])
            player.command("sound", {"value": "on"}, "test")
        self.assertEqual(player.started, [(1, "walk")])

    def test_off_goes_on_from_about_the_same_place(self):
        self.record("First phrase"); player = self.player(True); player.start_phrase(0, "test")
        player.page_event({"event": "audio-started", "kind": "phrase", "token": player.token, "currentTime": 1.25})
        player.command("sound", {"value": "off"}, "test")
        self.assertAlmostEqual(player.caption_remaining, 1.5, delta=0.1)       # half of the clip was heard, 3 s to read

    def test_switched_while_paused_play_goes_on_silently_or_says_the_phrase(self):
        self.record("First phrase"); player = self.player(True); player.start_phrase(0, "test")
        player.command("pause", {}, "test"); player.command("sound", {"value": "off"}, "test")
        player.command("play", {}, "test")
        self.assertEqual((player.status, player.started, player.caption_token), ("playing", [], player.token))
        player.command("pause", {}, "test"); player.command("sound", {"value": "on"}, "test")
        self.assertEqual(player.started, [])
        player.command("play", {}, "test")
        self.assertEqual(player.started, [(0, "walk")])

    def test_off_stops_a_spoken_answer(self):
        self.record("First phrase", "The answer"); player = self.player(True); player.start_phrase(0, "test")
        player.command("ask", {"text": "why?"}, "test"); player.command("answer", {"qid": "q1", "text": "The answer"}, "test")
        self.assertEqual(player.status, "answering")
        player.command("sound", {"value": "off"}, "test")
        self.assertEqual((player.status, player.sound), ("paused", False))

    def test_off_while_the_clip_is_being_made(self):
        player = self.player(True)
        def slow(text, voice):
            player.sound = False
            return self.cache / "x.mp3", {"durationSec": 2}
        with patch.object(codewalk, "tts", side_effect=slow):
            player.start_phrase(0, "test")
        self.assertIsNone(player.last_phrase["audio"])

    def test_wrong_value_and_no_change(self):
        player = self.player(False)
        self.assertFalse(player.command("sound", {"value": "loud"}, "test")["ok"])
        self.assertTrue(player.command("sound", {"value": "on"}, "test")["ok"])

    def test_captions_follow_the_speed(self):
        player = self.player(False); player.rate = 2.0; player.start_phrase(0, "test")
        player.caption_remaining, player.caption_updated = 3.0, 100.0
        player.update_caption_clock(101.0)
        self.assertEqual(player.caption_remaining, 1.0)

    def test_recordings_of_a_shared_walk_play_without_azure(self):
        self.record("First phrase"); walk_share.pack(self.script, self.file, voice=VOICE, audio=True, code=True)
        walk = walk_share.import_walk(self.file, self.project())["walk"]
        shutil.rmtree(self.cache); self.cache.mkdir()
        player = self.player(False, walk)
        with patch.object(codewalk, "tts", side_effect=AssertionError("Azure")):
            player.start_phrase(0, "test"); audio = player.last_phrase["audio"]
            self.assertEqual(audio, f"/audio/{codewalk.clip_key('First phrase', VOICE)}.mp3")
            player.voice = codewalk.VOICES[0]; player.start_phrase(0, "test")      # no Azure: still the recorded voice
            self.assertEqual(player.last_phrase["audio"], audio)
            player.start_phrase(1, "test")                                          # not recorded: a caption
            self.assertIsNone(player.last_phrase["audio"])
        server = codewalk.ThreadingHTTPServer(("127.0.0.1", 0), codewalk.make_handler(player)); server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start(); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"
        with codewalk.player_urlopen(url + audio, 10) as r:
            self.assertEqual((r.read(), r.headers["Content-Type"]), (MP3, "audio/mpeg"))
        with self.assertRaises(urllib.error.HTTPError) as refused:
            codewalk.player_urlopen(url + "/audio/" + "0" * 24 + ".mp3", 10)
        self.assertEqual(refused.exception.code, 403); refused.exception.close()
        with codewalk.player_urlopen(url + "/", 10) as r:                          # a drawing from someone else can't call home
            self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])

    def test_broken_recording_lists_are_ignored(self):
        audio = self.script.parent / "audio"; audio.mkdir()
        for text in ("", "[]", "{}", '{"voice": 3, "clips": {}}', '{"voice": "en", "clips": []}', '{"voice": "en", "clips": {"../../x": 1, "' + "a" * 24 + '": 1}}'):
            (audio / "clips.json").write_text(text)
            self.assertEqual(walk_share.load_recordings(self.script.parent)["clips"], {})


class Replace(Base):
    """A second import of a walk with the same name: kept beside it as before, or, when asked, moved whole to walks/.replaced/."""

    def two(self):
        """A listener that has the tour (version 5) and a file with a changed tour (version 6)."""
        walk_share.pack(self.script, self.file, code=True)
        listener = self.project()
        first = walk_share.import_walk(self.file, listener)
        self.raw["version"] = 6; self.raw["title"] = "The tour, again"
        self.script.write_text(json.dumps(self.raw), encoding="utf-8")
        newer = self.dir / "newer.codewalk.zip"
        walk_share.pack(self.script, newer, code=True)
        return listener, first, newer

    def test_the_check_says_what_is_there_and_the_plain_import_keeps_both(self):
        listener, first, newer = self.two()
        check = walk_share.import_walk(newer, listener, check=True)
        self.assertEqual((check["already"], check["folder"]), (False, "walks/tour-v6"))
        self.assertEqual((check["existing"]["folder"], check["existing"]["version"], check["existing"]["versions"]), ("walks/tour", 5, [5]))
        self.assertEqual(len(check["existing"]["token"]), 32)
        both = walk_share.import_walk(newer, listener)
        self.assertEqual((both["folder"], both["code"]), ("walks/tour-v6", "file"))
        self.assertNotIn("replacedTo", both)
        self.assertEqual(sorted(p.name for p in (listener / "walks").iterdir()), ["tour", "tour-v6"])
        again = walk_share.import_walk(newer, listener, check=True)          # the same file again: this walk is here already
        self.assertEqual((again["already"], again["folder"]), (True, "walks/tour-v6"))
        self.assertEqual(walk_share.import_walk(self.file, listener, check=True)["already"], True)

    def test_nothing_is_asked_when_there_is_no_walk_of_that_name_or_it_is_the_same(self):
        walk_share.pack(self.script, self.file, code=True)
        listener = self.project()
        self.assertIsNone(walk_share.import_walk(self.file, listener, check=True)["existing"])
        walk_share.import_walk(self.file, listener)
        self.assertIsNone(walk_share.import_walk(self.file, listener, check=True)["existing"])     # already: as before

    def test_replace_moves_the_old_walk_whole_and_puts_the_new_one_in_its_place(self):
        listener, first, newer = self.two()
        old_files = self.files(listener / "walks" / "tour")
        token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        done = walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual((done["folder"], done["already"], done["code"]), ("walks/tour", False, "file"))
        self.assertRegex(done["replacedTo"], r"^walks/\.replaced/tour-\d{8}T\d{6}Z$")
        self.assertEqual(json.loads(Path(done["walk"]).read_text(encoding="utf-8"))["version"], 6)
        self.assertEqual(self.files(listener / done["replacedTo"]), old_files)               # everything of the old one, nothing lost
        self.assertEqual(json.loads((listener / done["replacedTo"] / "tour.v5.walk.json").read_text(encoding="utf-8"))["version"], 5)
        self.assertEqual(sorted(p.name for p in (listener / "walks").iterdir()), [".replaced", "tour"])
        self.assertEqual(codewalk.validate(codewalk.load_script(done["walk"]), Path(done["walk"]).parent)["status"], "PASS")
        self.assertEqual(walk_share.import_walk(newer, listener)["already"], True)          # and it is found as the same walk, not the old one

    def test_replace_twice_in_one_second_does_not_collide(self):
        listener, first, newer = self.two()
        token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        with patch.object(walk_share, "datetime") as clock:
            clock.now.return_value = __import__("datetime").datetime(2026, 12, 14, 12, 0, 0, tzinfo=__import__("datetime").timezone.utc)
            one = walk_share.import_walk(newer, listener, replace=token)
            self.assertEqual(one["replacedTo"], "walks/.replaced/tour-20261214T120000Z")
            self.raw["title"] = "The tour, third"; self.raw["version"] = 7
            self.script.write_text(json.dumps(self.raw), encoding="utf-8")
            third = self.dir / "third.codewalk.zip"
            walk_share.pack(self.script, third, code=True)
            token = walk_share.import_walk(third, listener, check=True)["existing"]
            self.assertEqual(token["versions"], [6])
            two = walk_share.import_walk(third, listener, replace=token["token"])
            self.assertEqual(two["replacedTo"], "walks/.replaced/tour-20261214T120000Z-2")

    def test_the_versions_that_are_there_are_listed(self):
        listener, first, newer = self.two()
        walk_share.import_walk(newer, listener)                                               # tour (5) and tour-v6 (6)
        self.raw["version"] = 7; self.raw["title"] = "The tour, third"
        self.script.write_text(json.dumps(self.raw), encoding="utf-8")
        third = self.dir / "third.codewalk.zip"
        walk_share.pack(self.script, third, code=True)
        self.assertEqual(walk_share.import_walk(third, listener, check=True)["existing"]["versions"], [6, 5])

    def test_a_walk_with_many_versions_is_named_by_its_newest(self):
        listener, first, newer = self.two()                                                   # only the first five files were read once
        tour, raw = listener / "walks" / "tour", dict(self.raw, version=5)
        for version in [*range(1, 5), *range(6, 13)]:
            (tour / f"tour.v{version}.walk.json").write_text(json.dumps(dict(raw, version=version)), encoding="utf-8")
        there = walk_share.import_walk(newer, listener, check=True)["existing"]
        self.assertEqual((there["version"], there["versions"]), (12, list(range(12, 0, -1))))

    def test_replace_notices_a_change_that_keeps_size_and_time(self):
        listener, first, newer = self.two()
        tour = next((listener / "walks" / "tour").glob("*.walk.json")); token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        st, text = tour.stat(), tour.read_text(encoding="utf-8")
        changed = text.replace("First phrase", "Fjrst phrase", 1); self.assertNotEqual(text, changed)
        tour.write_text(changed, encoding="utf-8", newline=""); os.utime(tour, ns=(st.st_atime_ns, st.st_mtime_ns))
        with self.assertRaisesRegex(bundles.BundleError, "has changed since you were asked"):
            walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual(tour.read_text(encoding="utf-8"), changed)

    def test_a_change_during_the_move_puts_the_old_walk_back(self):
        listener, first, newer = self.two(); tour = listener / "walks" / "tour"
        token, real = walk_share.import_walk(newer, listener, check=True)["existing"]["token"], os.rename
        def slow(a, b):
            if Path(a) == tour:
                (tour / "notes.txt").write_text("written in the last moment")
            real(a, b)
        with mock.patch.object(walk_share, "_rename", slow), self.assertRaisesRegex(bundles.BundleError, "has changed since you were asked"):
            walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual((tour / "notes.txt").read_text(), "written in the last moment")
        self.assertFalse((listener / "walks" / ".replaced").exists())

    def test_replace_is_refused_when_the_old_walk_changed_after_the_question(self):
        listener, first, newer = self.two()
        token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        (listener / "walks" / "tour" / "notes.txt").write_text("someone added this\n")
        before = self.files(listener)
        with self.assertRaisesRegex(bundles.BundleError, "has changed since you were asked"):
            walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual(self.files(listener), before)
        shutil.rmtree(listener / "walks" / "tour")                                            # gone: also not what was asked about
        with self.assertRaisesRegex(bundles.BundleError, "has changed since you were asked"):
            walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual(sorted(p.name for p in (listener / "walks").iterdir()), [])

    def test_a_failed_second_step_puts_the_old_walk_back(self):
        listener, first, newer = self.two()
        before = self.files(listener)
        token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        real, calls = os.rename, []

        def rename(a, b):
            calls.append((Path(a).name, Path(b).parent.name))
            if Path(b).name == "tour" and Path(a).name.startswith(".codewalk-import-"):
                raise PermissionError(13, "in use")
            return real(a, b)
        with patch.object(walk_share, "_rename", rename), patch.object(walk_share.time, "sleep"):
            with self.assertRaisesRegex(bundles.BundleError, "The old walk is where it was"):
                walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual(self.files(listener), before)                                        # the old walk is back; nothing else is left
        self.assertEqual(sorted(p.name for p in (listener / "walks").iterdir()), ["tour"])
        self.assertEqual(calls[1][0].startswith(".codewalk-import-"), True)
        self.assertEqual(calls[-1][1], "walks")                                               # the last move was the undo, into walks/
        self.assertEqual(walk_share.import_walk(newer, listener, check=True)["existing"]["token"], token)    # even its times are as they were

    def test_when_the_undo_fails_too_it_says_where_the_old_walk_is(self):
        listener, first, newer = self.two()
        token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        real = os.rename

        def rename(a, b):
            if Path(a).name.startswith(".codewalk-import-") or (Path(b).name == "tour" and Path(a).parent.name == ".replaced"):
                raise PermissionError(13, "in use")
            return real(a, b)
        with patch.object(walk_share, "_rename", rename), patch.object(walk_share.time, "sleep"):
            with self.assertRaisesRegex(bundles.BundleError, r"could not be moved back. It is in walks/\.replaced/tour-"):
                walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual(len(list((listener / "walks" / ".replaced").iterdir())), 1)          # nothing was lost

    def test_windows_refusing_the_first_move_changes_nothing_and_says_so(self):
        listener, first, newer = self.two()
        before = self.files(listener)
        token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        error = PermissionError(13, "Access is denied"); error.winerror = 5
        with patch.object(walk_share, "_rename", side_effect=error), patch.object(walk_share.time, "sleep"):
            with self.assertRaisesRegex(bundles.BundleError, "Windows won't let go of walks/tour.*Nothing was changed"):
                walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual(self.files(listener), before)
        self.assertFalse((listener / "walks" / ".replaced").exists())                         # not even the empty folder

    def test_replaced_walks_are_not_scanned_or_offered(self):
        listener, first, newer = self.two()
        token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        done = walk_share.import_walk(newer, listener, replace=token)
        self.assertEqual(walk_share.import_walk(newer, listener)["already"], True)
        stale = self.dir / "stale.codewalk.zip"
        self.raw["version"] = 5; self.raw["title"] = "The tour"
        self.script.write_text(json.dumps(self.raw), encoding="utf-8")
        walk_share.pack(self.script, stale, code=True)
        # the old version 5 sits only in walks/.replaced/: it is not "here already", and the question names only what is in walks/tour
        check = walk_share.import_walk(stale, listener, check=True)
        self.assertEqual((check["already"], check["existing"]["versions"]), (False, [6]))
        self.assertEqual(check["folder"], "walks/tour-v5")

    def test_a_link_in_place_of_the_walk_is_never_moved(self):
        walk_share.pack(self.script, self.file, code=True)
        listener = self.project(); outside = self.dir / "outside"; outside.mkdir(); (outside / "keep.txt").write_text("x")
        (listener / "walks").mkdir(); self.link(listener / "walks" / "tour", outside)
        check = walk_share.import_walk(self.file, listener, check=True)
        self.assertIsNone(check["existing"])                                                  # no question: Replace is not offered
        with self.assertRaisesRegex(bundles.BundleError, "has changed since you were asked"):
            walk_share.import_walk(self.file, listener, replace="0" * 32)
        self.assertTrue((outside / "keep.txt").exists())

    def test_replace_keeps_the_other_protections(self):
        listener, first, newer = self.two()
        token = walk_share.import_walk(newer, listener, check=True)["existing"]["token"]
        with self.assertRaisesRegex(bundles.BundleError, "changed since"):
            walk_share.import_walk(newer, listener, replace=token, expect="0" * 64)
        self.assertEqual(sorted(p.name for p in (listener / "walks").iterdir()), ["tour"])
        sha = walk_share.import_walk(newer, listener, check=True)["sha256"]
        walk_share.import_walk(newer, listener, expect=sha, replace=token)
        self.assertEqual([p.name for p in (listener / "walks").glob(".codewalk-import-*")], [])   # the staging folder is gone

    def test_the_command_line_takes_replace(self):
        listener, first, newer = self.two()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(codewalk.main(["import", "--file", str(newer), "--project", str(listener), "--check"]), 0)
        token = json.loads(out.getvalue())["existing"]["token"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(codewalk.main(["import", "--file", str(newer), "--project", str(listener), "--replace", token]), 0)
        self.assertIn("replacedTo", json.loads(out.getvalue()))


class Estimate(Base):
    def test_the_time_follows_the_limit_of_18_a_minute(self):
        t = codewalk.THROTTLE
        self.assertEqual((t.limit, t.window), (18, 60.0))
        self.assertEqual([t.seconds_for(n) for n in (0, 1, 18, 19, 36, 37, 75)], [0, 2, 36, 62, 96, 122, 246])   # 75 phrases took 247 s for real
        slow = codewalk.Throttle(limit=6, window=30.0)
        self.assertEqual(slow.seconds_for(13), 2 * 30 + 2)

    def test_the_check_says_how_long_each_choice_takes(self):
        self.record("First phrase")
        summary = walk_share.pack(self.script, None, voice=VOICE)
        self.assertEqual((summary["phrases"], summary["recorded"]), (2, 1))
        self.assertEqual((summary["estimateMissingSec"], summary["estimateAllSec"]), (codewalk.THROTTLE.seconds_for(1), codewalk.THROTTLE.seconds_for(2)))

    def test_the_progress_file_follows_the_recording(self):
        progress, seen = self.dir / "progress.json", []

        def fake_tts(text, voice, fresh=False):
            seen.append(json.loads(progress.read_text(encoding="utf-8")))
            mp3, meta = codewalk.clip_paths(text, voice)
            mp3.write_bytes(MP3); meta.write_text(json.dumps({"durationSec": 2.5, "text": text}))
            return mp3, {"durationSec": 2.5}
        with patch.object(codewalk, "tts", fake_tts):
            walk_share.pack(self.script, self.file, voice=VOICE, audio=True, make_audio=True, progress=progress)
        self.assertEqual([(p["done"], p["total"]) for p in seen], [(0, 2), (1, 2)])
        self.assertEqual(seen[0]["leftSec"], codewalk.THROTTLE.seconds_for(2))
        self.assertEqual(json.loads(progress.read_text(encoding="utf-8")), {"done": 2, "total": 2, "leftSec": 0})
        self.assertEqual([p.name for p in self.dir.glob("progress.json*")], ["progress.json"])    # no half-written leftover

    def test_no_progress_when_nothing_is_recorded_and_a_bad_path_never_stops_the_export(self):
        self.record("First phrase", "Second phrase")
        progress = self.dir / "progress.json"
        walk_share.pack(self.script, self.file, voice=VOICE, audio=True, progress=progress)
        self.assertFalse(progress.exists())
        walk_share._progress(self.dir / "no" / "such" / "folder" / "p.json", 1, 2)               # must not raise

    def test_the_readme_names_the_menu_entry(self):
        walk_share.pack(self.script, self.file)
        with zipfile.ZipFile(self.file) as z:
            readme = z.read("README.txt").decode("utf-8")
        self.assertIn("Import a Walk\u2026", readme)
        self.assertNotIn("choose Import Walk", readme)
        self.assertIn("\u21c5", readme)


if __name__ == "__main__":
    unittest.main()
