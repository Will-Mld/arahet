"""Share a walk with someone else: one file, and back into a project. Standard library only.

pack      writes <walk>.codewalk.zip: the walk, its diagrams, its voice recordings and, if the author adds it, the code
          files it shows. The listener needs no Azure key for the recordings, and no project if the code is in the file.
import    checks such a file and adds the walk to a project as walks/<id>/, where every other walk is. Nothing that
          exists is overwritten or deleted (a walk with the same name is kept beside the new one, or, if the user says so,
          moved whole to walks/.replaced/), and an import that fails leaves nothing behind.

A shared file comes from someone else, so import trusts nothing in it: plain relative paths only, a fixed set of file
kinds, checksums, size limits, no active SVG, recordings that belong to the walk's own texts, and only those code files
that the walk points to. It runs nothing from the file.
"""
from __future__ import annotations

import copy
import hashlib
import io
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import time
import zipfile

import bundles
from bundles import BundleError, digest, read_file, safe_path, source_file, validate_svg
import walk_schema

FORMAT = "codewalk-bundle-v2"                    # v1 (bundles.py): a reference to a public project, without sound
MAX_FILE, MAX_TOTAL, MAX_MEMBERS = bundles.MAX_FILE, bundles.MAX_TOTAL, bundles.MAX_MEMBERS
KEY = re.compile(r"[0-9a-f]{24}")                # a recording's name: codewalk.clip_key(text, voice)
VOICE = re.compile(r"[A-Za-z0-9-]{2,60}")
WALK_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.walk\.json")
PAPERS = bundles.LICENSE_NAMES + bundles.NOTICE_NAMES
STAGING = re.compile(r"\.codewalk-import-[0-9a-f]{12}")
REPLACED = ".replaced"                           # walks/.replaced/: where a walk goes that the user chose to replace; nothing scans it
_rename = os.rename                              # one place for every move of a folder (tests make it fail)
# files that a build tool, the CI or a coding agent may act on by itself: the listener is told when the code has some. The IDEA
# plugin asks with the same list when an agent wants to create such a file (WalkChanger.java; its checks compare the two)
ACTIVE = {"build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "pom.xml", "package.json", "makefile",
          "build.xml", "cmakelists.txt", "cargo.toml", "pyproject.toml", "setup.py", "conftest.py", "jenkinsfile", "dockerfile",
          "gradlew", "mvnw", "claude.md", "agents.md", "gemini.md", "skill.md", "copilot-instructions.md"}
ACTIVE_KINDS = (".gradle", ".gradle.kts", ".sh", ".bat", ".cmd", ".ps1")


def is_active(path: str) -> bool:
    """Whether something may act on this file by itself: a known name or kind, or anything in a folder or file that starts with a dot."""
    name = path.split("/")[-1].lower()
    return name in ACTIVE or name.endswith(ACTIVE_KINDS) or any(part.startswith(".") for part in path.split("/"))


# ----------------------------------------------------------------------------- recordings beside a walk

def load_recordings(folder) -> dict:
    """The voice recordings that came with a walk (audio/ beside it): {"voice", "clips": {key: {"file", "durationSec"}}}."""
    none = {"voice": None, "clips": {}}
    if folder is None:
        return none
    audio = Path(folder) / "audio"
    try:
        index = json.loads((audio / "clips.json").read_text(encoding="utf-8"))
        voice, clips = index["voice"], {}
        if not VOICE.fullmatch(voice):
            return none
        for key, seconds in index["clips"].items():
            file = audio / f"{key}.mp3"
            if KEY.fullmatch(key) and file.is_file() and not file.is_symlink():
                clips[key] = {"file": file, "durationSec": float(seconds)}
        return {"voice": voice, "clips": clips}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return none


# ----------------------------------------------------------------------------- what is shared of a walk

def _plain(obj: dict, *names: str) -> dict:
    return {k: copy.deepcopy(obj[k]) for k in names if k in obj}


def shareable(raw: dict) -> dict:
    """What a listener hears and sees, and nothing else: an author's walk also holds requests to the agent that wrote it,
    claim numbers, and whatever a tool has added. Only the fields named here go into a file, or come out of one."""
    def phrase(ph):
        out = _plain(ph, "id", "text", "diagram", "diagramComponents", "diagramFocus", "pauseAfter")
        if "code" in ph:
            out["code"] = _plain(ph["code"], "file", "start", "end", "anchor")
        if "action" in ph:                               # a step that the walk suggests: the player shows it
            out["action"] = _plain(ph["action"], "kind", "where", "do", "why", "status")
        return out
    walk = _plain(raw, "schema", "id", "version", "title")
    walk["project"] = _plain(raw["project"], "name", "root")
    if "defaults" in raw:
        walk["defaults"] = _plain(raw["defaults"], "gapMs")
    if "diagrams" in raw:
        walk["diagrams"] = {did: _plain(d, "title", "source", "svg") for did, d in raw["diagrams"].items()}
    walk["chapters"] = [{**_plain(ch, "id", "title"), "items": [{**_plain(it, "id", "title"), "phrases": [phrase(ph) for ph in it["phrases"]]}
                                                                for it in ch["items"]]} for ch in raw["chapters"]]
    return walk


# ----------------------------------------------------------------------------- pack

def _text_info(data: bytes) -> dict:
    """Line endings don't count: Git may have changed them on the listener's machine."""
    try:
        lines = len(data.decode("utf-8").splitlines())
    except UnicodeDecodeError as error:
        raise BundleError("a code file is not UTF-8 text") from error
    return {"sha256": digest(data.replace(b"\r\n", b"\n")), "lines": lines}


def _phrases(raw: dict) -> list[dict]:
    return [ph for ch in raw["chapters"] for it in ch["items"] for ph in it["phrases"]]


def _code_paths(raw: dict) -> list[str]:
    return sorted({safe_path(ph["code"]["file"]) for ph in _phrases(raw) if ph.get("code")})


def _problems(findings: list[dict]) -> str:
    shown = "; ".join(f"{f['phrase'] + ' ' if f.get('phrase') else ''}{f['detail']}" for f in findings[:5])
    return shown + (f"; and {len(findings) - 5} more" if len(findings) > 5 else "")


def _origin(raw: dict, root: Path, paths: list[str]) -> dict:
    """Which project the walk is about, so that a listener can find it. No local path, no sign-in data in the address."""
    top, commit = bundles._git(root, "rev-parse", "--show-toplevel"), bundles._git(root, "rev-parse", "HEAD")
    sub = root.relative_to(Path(top).resolve()).as_posix() if top and Path(top).resolve() in (root, *root.parents) else None
    known = bool(sub and commit and paths and bundles._git(root, "ls-files", "--error-unmatch", "--", *paths[:200]) is not None)
    remote = bundles._git(root, "remote", "get-url", "origin") if known else None
    return {"name": str(raw["project"].get("name") or root.name), "repository": bundles.clean_remote(remote) if remote else None,
            "commit": commit if known else None, "root": _relative_root("../../" + sub if known and sub != "." else "../.." if known else raw["project"]["root"]),
            "changed": bool(known and bundles._git(root, "status", "--porcelain", "--", *paths[:200]))}


def _relative_root(value: str) -> str:
    """Where the code is, seen from the walk's folder; an absolute path is nobody else's business."""
    value = value.replace("\\", "/")
    return value if re.fullmatch(r"(?:\.\.|\.|[A-Za-z0-9_. -]+)(?:/(?:\.\.|\.|[A-Za-z0-9_. -]+))*/?", value) else "../.."


def pack(script, out=None, project_root=None, voice=None, audio=False, make_audio=False, code=False, force=False, new_audio=False, progress=None) -> dict:
    """``out`` None: writes nothing and says what a file would hold (for a dialog). ``make_audio`` records the phrases that
    have no recording yet; ``new_audio`` records all of them again: those made with a free Azure key may not be shared.
    ``progress``: a file that is rewritten before each phrase is recorded (see ``_progress``), for a program that shows it."""
    import codewalk
    script = Path(script).resolve()
    raw = json.loads(read_file(script).decode("utf-8"))
    loaded = codewalk.load_script(script, str(project_root) if project_root else None)
    checked = codewalk.validate(loaded, script.parent)
    if checked["status"] != "PASS":
        raise BundleError("The walk has problems, so it can't be exported: " + _problems(checked["findings"]))
    root = codewalk.win_to_wsl(loaded["project"]["root"]).resolve()
    paths = _code_paths(raw)
    sources = {path: read_file(source_file(root, path)) for path in paths}
    papers = {name: read_file(root / name) for name in PAPERS if (root / name).is_file() and not (root / name).is_symlink()} if paths else {}
    origin = _origin(raw, root, paths)

    own = load_recordings(script.parent)
    voice = voice or own["voice"] or codewalk.VOICES[0]
    texts = list(dict.fromkeys(ph["text"] for ph in loaded["_flat"]))

    def clip(text):
        """The recording of a text if there is one: beside the walk, else in this computer's cache."""
        key = codewalk.clip_key(text, voice)
        if key in own["clips"]:
            return key, own["clips"][key]["file"], own["clips"][key]["durationSec"]
        mp3, meta = codewalk.clip_paths(text, voice)
        if mp3.is_file() and meta.is_file():
            return key, mp3, float(json.loads(meta.read_text(encoding="utf-8")).get("durationSec") or 0.0)
        return None

    missing = [text for text in texts if clip(text) is None]
    summary = {"status": "PASS", "title": raw["title"], "version": raw.get("version", 1), "phrases": len(texts), "voice": voice,
               "recorded": len(texts) - len(missing), "missingChars": sum(map(len, missing)), "chars": sum(map(len, texts)),
               "estimateMissingSec": codewalk.THROTTLE.seconds_for(len(missing)), "estimateAllSec": codewalk.THROTTLE.seconds_for(len(texts)),
               "codeFiles": len(paths), "codeBytes": sum(map(len, sources.values())), "licenses": sorted(papers),
               "repository": origin["repository"], "commit": origin["commit"]}
    if out is None:
        return summary
    out = Path(out)
    if out.exists() and not force:
        raise BundleError(f"{out} exists already")

    members: dict[str, bytes] = {}
    walk = shareable(raw)
    walk["project"]["root"] = "../.."
    for did, diagram in (walk.get("diagrams") or {}).items():
        for field, kind in (("source", ".puml"), ("svg", ".svg")):
            if field not in diagram:
                continue
            file = (script.parent / diagram[field]).resolve()
            if file.suffix.lower() != kind:
                raise BundleError(f"The diagram {did} has an unexpected file type: {file.name}")
            inside = script.parent in file.parents
            target = safe_path(file.relative_to(script.parent).as_posix() if inside else f"assets/shared-{digest(did.encode())[:8]}{kind}")
            if not target.startswith("assets/"):
                target = "assets/" + target
            data = read_file(file)
            if kind == ".svg":
                try:
                    validate_svg(data)
                except BundleError as error:
                    raise BundleError(f"The diagram {did} can't go into the file, because it has links, pictures or active parts ({error})") from error
            if members.setdefault("walk/" + target, data) != data:
                raise BundleError(f"Two diagrams want the same file name: {target}")
            diagram[field] = target
    clips = {}
    if audio:
        todo = len(texts) if new_audio else len(missing) if make_audio else 0
        made = 0
        for text in texts:
            found = clip(text)
            if new_audio or (make_audio and found is None):  # needs the Azure consent and key, as playing does
                _progress(progress, made, todo)
                file, meta = codewalk.tts(text, voice, fresh=new_audio)
                made += 1
                found = codewalk.clip_key(text, voice), file, float(meta.get("durationSec") or 0.0)
            if found:
                key, file, seconds = found
                clips[key] = round(seconds, 3)
                members[f"walk/audio/{key}.mp3"] = read_file(file)
        _progress(progress, made, todo)
    if code:
        members.update({"code/" + path: data for path, data in sources.items()})
        members.update({"LICENSES/" + name: data for name, data in papers.items()})
    name = script.name if WALK_FILE.fullmatch(script.name) else folder_name(raw["id"]) + ".walk.json"
    members["walk/" + name] = (json.dumps(walk, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    where = origin["repository"] or "a project that is not published"
    members["README.txt"] = (
        f"{raw['title']} (version {raw.get('version', 1)})\n\n"
        "A narrated walk for Codewalk. To listen to it in IntelliJ IDEA: install the Codewalk plugin, open a project,\n"
        "and choose Import a Walk… under the ⇅ button next to the walk list in the Codewalk panel.\n"
        "From the command line: python3 codewalk.py import --file <this file> --project <your project's folder>\n\n"
        + (f"The voice is synthetic: {len(clips)} of {len(texts)} phrases were recorded with Microsoft Azure Speech ({voice}).\n" if clips else
           "There are no voice recordings in this file: the text shows as captions, or your own Azure Speech key reads it.\n")
        + f"It is about: {origin['name']}, {where}" + (f", commit {origin['commit']}" if origin["commit"] else "")
        + (" with changes that are not in that commit" if origin["changed"] else "") + ".\n"
        + (("The code files it shows are included" + (", with the project's license files" if papers else "") + ". They belong to their authors.\n") if code and paths else
           "The code it shows is not included: import it into that project.\n" if paths else "")).encode("utf-8")
    manifest = {"format": FORMAT, "codewalkVersion": codewalk.VERSION, "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "walk": {"id": raw["id"], "version": raw.get("version", 1), "title": raw["title"], "file": name},
                "project": origin,
                "files": [{"path": path, **_text_info(data)} for path, data in sources.items()], "codeIncluded": bool(code and paths),
                "audio": {"voice": voice, "clips": clips},
                "members": {member: {"sha256": digest(data), "bytes": len(data)} for member, data in sorted(members.items())}}
    if sum(map(len, members.values())) > MAX_TOTAL or len(members) + 1 > MAX_MEMBERS:
        raise BundleError("The walk is too big for one file")
    out.parent.mkdir(parents=True, exist_ok=True)
    draft = out.with_name(f".{out.name}.{secrets.token_hex(4)}.part")
    try:
        with zipfile.ZipFile(draft, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False) + "\n")
            for member, data in sorted(members.items()):
                archive.writestr(member, data, zipfile.ZIP_STORED if member.endswith(".mp3") else zipfile.ZIP_DEFLATED)
        _check_manifest(manifest)                        # what import will refuse is refused here already
        if force:
            os.replace(draft, out)
        else:
            _publish(draft, out)
    finally:
        draft.unlink(missing_ok=True)
    return {**summary, "out": str(out), "bytes": out.stat().st_size, "audio": len(clips), "code": manifest["codeIncluded"]}


def _publish(draft: Path, out: Path) -> None:
    """Gives the finished file its name if nothing has that name. The name is taken in one step that fails if a file is there:
    a rename alone overwrites, on Linux, a file that another program made after a look at the folder."""
    try:
        out.open("xb").close()
    except FileExistsError:
        raise BundleError(f"{out} exists already") from None
    try:
        os.replace(draft, out)
    except OSError:
        out.unlink(missing_ok=True)                      # only the empty file from above
        raise


def _progress(path, done: int, total: int) -> None:
    """Says how far the recording is, for a program that shows it: {"done", "total", "leftSec"}. Written whole and moved into place,
    so that a reader never sees half of it. A progress file that can't be written never stops the export."""
    if not path or not total:
        return
    import codewalk
    try:
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(json.dumps({"done": done, "total": total, "leftSec": codewalk.THROTTLE.seconds_for(total - done)}) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


# ----------------------------------------------------------------------------- import: the file

def folder_name(ident: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", ident).strip("-.")[:80].rstrip("-.") or "walk"
    try:
        return safe_path(name)
    except BundleError:
        return "walk-" + name                            # a name Windows keeps for itself, such as "con"


def _need(ok, what):
    if not ok:
        raise BundleError("This is not a valid walk file: " + what)


def _check_manifest(m: dict) -> None:
    if isinstance(m, dict) and m.get("format") == bundles.FORMAT:
        raise BundleError("This file was made with the older `codewalk.py export`. Play it with `serve --bundle`, or ask its author to export it again")
    _need(isinstance(m, dict) and m.get("format") == FORMAT, "unknown format (a newer Codewalk may have made it)")
    walk, project, files, audio, members = (m.get(k) for k in ("walk", "project", "files", "audio", "members"))
    _need(all(isinstance(x, dict) for x in (walk, project, audio, members)) and isinstance(files, list), "its contents list is broken")
    _need(all(isinstance(walk.get(k), str) and walk[k].strip() for k in ("id", "title", "file")) and len(walk["title"]) <= 500 and len(walk["id"]) <= 200
          and type(walk.get("version")) is int and 1 <= walk["version"] <= 1_000_000, "the walk's name or version")
    _need(WALK_FILE.fullmatch(walk["file"]), "the walk's file name")
    _need(isinstance(project.get("name"), str) and isinstance(project.get("root"), str)
          and all(project.get(k) is None or isinstance(project[k], str) for k in ("repository", "commit")), "the project")
    _need(type(m.get("codeIncluded")) is bool, "the code flag")
    _need(len(members) + 1 <= MAX_MEMBERS and len(files) <= MAX_MEMBERS, "too many files")
    total, seen = 0, set()
    for name, info in members.items():
        safe_path(name)
        _need(name.casefold() not in seen, "two files with the same name")
        seen.add(name.casefold())
        _need(isinstance(info, dict) and isinstance(info.get("sha256"), str) and type(info.get("bytes")) is int and 0 <= info["bytes"] <= MAX_FILE, "a file's size or checksum")
        total += info["bytes"]
    _need(total <= MAX_TOTAL, "it is too big")
    paths = []
    for info in files:
        _need(isinstance(info, dict) and isinstance(info.get("path"), str) and isinstance(info.get("sha256"), str), "the code list")
        path = safe_path(info["path"])
        _need(not any(re.fullmatch(r"\.git|git~\d+", part, re.IGNORECASE) for part in path.split("/")), "it points into a .git folder")
        paths.append(path)
    _need(len({p.casefold() for p in paths}) == len(paths), "the code list")
    _need(isinstance(audio.get("clips"), dict) and isinstance(audio.get("voice"), str) and VOICE.fullmatch(audio["voice"])
          and all(KEY.fullmatch(k) and type(v) in (int, float) and 0 <= v < 600 for k, v in audio["clips"].items()), "the recordings list")
    # every file has a place and a reason: nothing else may be in there
    expected = {"README.txt", "walk/" + walk["file"]} | {f"walk/audio/{k}.mp3" for k in audio["clips"]}
    if m["codeIncluded"]:
        expected |= {"code/" + p for p in paths}
    others = set(members) - expected
    _need(expected <= set(members), "a file is missing")
    _need(all(re.fullmatch(r"walk/assets/.+\.(?:puml|svg)", n) or (m["codeIncluded"] and n in {"LICENSES/" + p for p in PAPERS}) for n in others),
          "it holds files that don't belong to a walk")


def read_shared(path, expect=None) -> tuple[dict, dict[str, bytes], dict, str]:
    """Checks the whole file; returns its manifest, its files, the walk and the file's checksum. ``expect``: the checksum
    of the file that the user agreed to; another one at the same place is refused."""
    import codewalk
    path = Path(path)
    try:
        if not path.is_file():
            raise BundleError(f"{path} is not a file")
        size = path.stat().st_size
        if size > MAX_TOTAL:
            raise BundleError("This is not a valid walk file: it is too big")
        with path.open("rb") as file:                    # read once: what is checked is what is imported
            content = file.read(size + 1)                # not MAX_TOTAL + 1: that much memory is asked for at once, and can be refused
        _need(len(content) <= MAX_TOTAL, "it is too big")
        checksum = digest(content)
        if expect and checksum != expect:
            raise BundleError("The file has changed since it was checked. Import it again")
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            infos = archive.infolist()
            _need(len(infos) <= MAX_MEMBERS, "too many files")
            total = 0
            for info in infos:
                kind = stat.S_IFMT(info.external_attr >> 16)
                _need(not info.is_dir() and kind in (0, stat.S_IFREG) and not info.flag_bits & 1 and "\x00" not in info.orig_filename,
                      "a link, a folder or an encrypted entry")
                total += info.file_size
                _need(info.file_size <= MAX_FILE and total <= MAX_TOTAL, "it is too big")
            names = [info.filename for info in infos]
            _need(len({n.casefold() for n in names}) == len(names) and "manifest.json" in names, "its contents list is missing or doubled")
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            _check_manifest(manifest)
            _need(set(names) == set(manifest["members"]) | {"manifest.json"}, "its files are not the ones it lists")
            data = {}
            for name, info in manifest["members"].items():
                content = archive.read(name)
                _need(len(content) == info["bytes"] and digest(content) == info["sha256"], f"{name} is damaged")
                data[name] = content
        walk = json.loads(data["walk/" + manifest["walk"]["file"]].decode("utf-8"))
        walk_schema.require(walk)
        _need((walk["id"], walk.get("version", 1), walk["title"]) == tuple(manifest["walk"][k] for k in ("id", "version", "title")), "the walk is not the one it names")
        _need(_code_paths(walk) == sorted(safe_path(f["path"]) for f in manifest["files"]), "the code list is not the walk's")
        used = set()
        for did, diagram in (walk.get("diagrams") or {}).items():
            for field in ("source", "svg"):
                if field in diagram:
                    target = "walk/" + safe_path(diagram[field])
                    _need(target.startswith("walk/assets/") and target in data, f"the diagram {did} has no file")
                    used.add(target)
        _need(used == {n for n in data if n.startswith("walk/assets/")}, "it holds drawings that the walk doesn't use")
        for name in used:
            if name.endswith(".svg"):
                validate_svg(data[name])
        voice = manifest["audio"]["voice"]
        keys = {codewalk.clip_key(ph["text"], voice) for ph in _phrases(walk)}
        for key in manifest["audio"]["clips"]:
            head = data[f"walk/audio/{key}.mp3"][:3]
            _need(key in keys and (head == b"ID3" or (len(head) == 3 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)), "a recording doesn't belong to the walk")
        if manifest["codeIncluded"]:
            for info in manifest["files"]:
                _need(_text_info(data["code/" + info["path"]])["sha256"] == info["sha256"], f"{info['path']} is damaged")
        return manifest, data, shareable(walk), checksum
    except (zipfile.BadZipFile, KeyError, TypeError, AttributeError, UnicodeDecodeError, json.JSONDecodeError, RuntimeError,
            NotImplementedError, RecursionError, EOFError, walk_schema.InvalidWalk) as error:
        raise BundleError(f"This is not a valid walk file: {str(error)[:300]}") from error


# ----------------------------------------------------------------------------- import: into a project

def _compare(root: Path, files: list[dict]) -> dict:
    """The walk's code files in a folder: which are the same, differ or are not there."""
    same, different, missing = [], [], []
    for info in files:
        try:
            data = read_file(source_file(root, info["path"]))
            (same if _text_info(data)["sha256"] == info["sha256"] else different).append(info["path"])
        except (BundleError, OSError):
            missing.append(info["path"])
    return {"same": same, "different": different, "missing": missing}


def _some(paths: list[str]) -> str:
    return ", ".join(paths[:4]) + (f" and {len(paths) - 4} more" if len(paths) > 4 else "")


def _inside(project: Path, folder: Path) -> Path | None:
    """The folder if it really is in the project; a link or a junction on the way is not followed."""
    real = folder.resolve()
    return real if (real == project or project in real.parents) and os.path.normcase(real) == os.path.normcase(os.path.normpath(folder)) else None


def _is_here(script: Path, project: Path, walk: dict, data: dict, manifest: dict) -> bool:
    """This file was imported before as ``script``: the same walk with the same drawings, recordings and code."""
    try:
        old = json.loads(read_file(script).decode("utf-8"))
        walk_schema.require(old)
        root = old["project"]["root"]
        old = shareable(old)
        old["project"]["root"] = walk["project"]["root"]
        code = _inside(project, script.parent / root)
        return (old == walk and code is not None
                and all(read_file(source_file(script.parent, name[len("walk/"):])) == content for name, content in data.items() if name.startswith(("walk/assets/", "walk/audio/")))
                and set(manifest["audio"]["clips"]) <= set(load_recordings(script.parent)["clips"])
                and not (manifest["codeIncluded"] and len(_compare(code, manifest["files"])["same"]) < len(manifest["files"])))
    except (BundleError, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False


def _clean_up(walks: Path) -> None:
    """An import that was killed (a crash, a power cut) could not remove its own folder; the next one does, after an hour."""
    for left in walks.glob(".codewalk-import-*"):
        try:
            if STAGING.fullmatch(left.name) and _inside(walks, left) and left.is_dir() and time.time() - left.stat().st_mtime > 3600:
                shutil.rmtree(left, ignore_errors=True)
        except OSError:
            continue


def _folder_token(folder: Path) -> str:
    """A short fingerprint of what is in a folder (names, sizes, times, contents; links are not followed): if it differs, the folder changed."""
    seen = []
    for here, dirs, names in os.walk(folder, followlinks=False):
        dirs.sort()
        for entry in sorted(dirs + names):
            path = Path(here) / entry
            try:
                st = path.lstat()
            except OSError:
                seen.append((path.relative_to(folder).as_posix(), -1, -1, -1, ""))
                continue
            content = ""
            if stat.S_ISREG(st.st_mode):
                try:
                    with path.open("rb") as file:
                        content = hashlib.file_digest(file, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else digest(file.read())
                except OSError:
                    content = "unreadable"
            seen.append((path.relative_to(folder).as_posix(), st.st_size, st.st_mtime_ns, st.st_mode, content))
    return digest(json.dumps(seen).encode("utf-8"))[:32]


def _existing(walks: Path, name: str) -> dict | None:
    """The walk that sits in walks/<name> now, if there is one, for the question "replace?": which versions of this walk are in
    the project (that folder and its -v<n> copies) and a fingerprint of the folder, so that a replace can tell if it changed."""
    here = walks / name
    if not os.path.lexists(here) or not here.is_dir() or not _inside(walks, here):
        return None                                      # a link or a file: not ours to move; the walk is kept beside it
    versions, own = [], None
    for folder in sorted([here, *walks.glob(name + "-v*")]):
        if folder.name != name and not re.fullmatch(re.escape(name) + r"-v\d+(?:-\d+)?", folder.name):
            continue
        if not folder.is_dir() or not _inside(walks, folder):
            continue
        for file in folder.glob("*.walk.json"):           # all of them: a walk that was changed often has many versions
            try:
                version = json.loads(read_file(file).decode("utf-8")).get("version", 1)
            except (BundleError, OSError, ValueError, AttributeError):
                continue
            if type(version) is int:
                versions.append(version)
                own = max(version, own or 0) if folder == here else own   # the newest one there
    return {"folder": f"walks/{name}", "version": own, "versions": sorted(set(versions), reverse=True), "token": _folder_token(here)}


def _replace_refused(error: OSError, folder: str) -> BundleError:
    if isinstance(error, PermissionError) or getattr(error, "winerror", None) in (5, 32):
        return BundleError(f"Windows won't let go of {folder}: a program still has it open, perhaps the player. Close the walk or stop the player and try again. Nothing was changed")
    return BundleError(f"{folder} could not be moved aside ({error.strerror or error}). Nothing was changed")


def _swap(walks: Path, name: str, staging: Path, token: str) -> str:
    """Puts the new walk in walks/<name> and the old one, whole, in walks/.replaced/<name>-<UTC time>. Nothing is deleted. If the second
    move fails, the first is undone. Returns where the old walk is, for the message."""
    old, trash = walks / name, walks / REPLACED
    if not (os.path.lexists(old) and old.is_dir() and _inside(walks, old)) or _folder_token(old) != token:
        raise BundleError(f"walks/{name} has changed since you were asked. Import the file again")
    if os.path.lexists(trash) and not (trash.is_dir() and _inside(walks, trash)):
        raise BundleError(f"walks/{REPLACED} is a link or a file, so the old walk can't be kept there. Nothing was changed")
    made = not os.path.lexists(trash)
    try:
        trash.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        kept = next(t for t in (trash / f"{name}-{stamp}", *(trash / f"{name}-{stamp}-{i}" for i in range(2, 1000))) if not os.path.lexists(t))
        for attempt in range(3):
            try:
                _rename(old, kept)
                break
            except OSError as error:
                if attempt == 2:
                    raise _replace_refused(error, f"walks/{name}") from error
                time.sleep(0.3)
        if _folder_token(kept) != token:                 # someone wrote to it between the check above and the move
            try:
                _rename(kept, old)
            except OSError as error:
                raise BundleError(f"walks/{name} changed while it was being replaced, and it could not be moved back. It is in walks/{REPLACED}/{kept.name}") from error
            raise BundleError(f"walks/{name} has changed since you were asked. Import the file again")
        try:
            for attempt in range(10):
                try:
                    _rename(staging, old)
                    return f"walks/{REPLACED}/{kept.name}"
                except OSError:
                    if attempt == 9:
                        raise
                    time.sleep(0.3)
        except OSError as error:
            try:
                _rename(kept, old)                       # undo: the old walk goes back where it was
            except OSError:
                raise BundleError(f"The new walk could not be put in place, and the old one could not be moved back. It is in walks/{REPLACED}/{kept.name}") from error
            raise BundleError(f"The new walk could not be put in place ({error.strerror or error}). The old walk is where it was") from error
    finally:
        if made:
            try:
                trash.rmdir()
            except OSError:
                pass
    raise AssertionError("unreachable")


def import_walk(file, project, check=False, expect=None, replace=None) -> dict:
    """Adds a shared walk to a project. ``check``: the same work and the same answer, but nothing stays on the disk.
    If walks/<id> exists and is not this very walk, the answer has ``existing`` (its versions and a ``token``), and the walk is
    added beside it as today. ``replace``: that token; the old walk is moved to walks/.replaced/ and the new one takes its place,
    if walks/<id> is still the one the token names."""
    import codewalk
    manifest, data, walk, checksum = read_shared(file, expect)
    project = codewalk.win_to_wsl(str(project)).resolve()
    if not project.is_dir():
        raise BundleError(f"{project} is not a folder")
    walks = project / "walks"
    if os.path.lexists(walks) and not (walks.is_dir() and _inside(project, walks)):
        raise BundleError("The project's walks folder is a link or a file: a walk can't be added there")
    name, files, clips = folder_name(walk["id"]), manifest["files"], manifest["audio"]["clips"]
    info = {"status": "PASS", "title": walk["title"], "version": walk.get("version", 1), "phrases": len({ph["text"] for ph in _phrases(walk)}),
            "audio": len(clips), "voice": manifest["audio"]["voice"], "codeFiles": len(files), "repository": manifest["project"]["repository"],
            "projectName": manifest["project"]["name"], "different": [], "active": [], "sha256": checksum, "existing": None}

    if walks.is_dir():                                   # the same walk again: say where it is instead of a second copy
        if not check:
            _clean_up(walks)                             # a look deletes nothing
        for old in sorted(walks.glob(name + "*/*.walk.json")):
            if _inside(walks, old) and _is_here(old, project, walk, data, manifest):
                return {**info, "already": True, "walk": str(old), "folder": f"walks/{old.parent.name}", "code": "unchanged"}

    existing = _existing(walks, name) if walks.is_dir() else None
    info["existing"] = existing
    if replace and not check and (not existing or existing["token"] != replace):
        raise BundleError(f"walks/{name} has changed since you were asked. Import the file again")

    # the code: this project's own files if they are the walk's, else the files in the shared file, else this project's as they are
    places, hint = ["../.."], manifest["project"]["root"]
    if re.fullmatch(r"\.\./\.\./[A-Za-z0-9_. /-]+", hint) and ".." not in hint.split("/")[2:]:
        places.insert(0, hint)
    folders = [(place, _inside(project, project / place[6:])) for place in places]     # "../.." is the project from walks/<id>/
    found = [(place, _compare(folder, files)) for place, folder in folders if folder]
    best = max(found, key=lambda f: (len(f[1]["same"]), -len(f[1]["missing"])))
    if len(best[1]["same"]) == len(files):
        root, code = best[0], "project" if files else "none"
    elif manifest["codeIncluded"]:
        root, code = "code", "file"
        info["active"] = sorted(f["path"] for f in files if is_active(f["path"]))
    elif not best[1]["missing"]:
        root, code = best[0], "project"
        info["different"] = best[1]["different"]
    else:
        where = manifest["project"]["repository"]
        raise BundleError(f"This walk shows code of the project \"{manifest['project']['name']}\"" + (f" ({where})" if where else "")
                          + f", and this project doesn't have {_some(best[1]['missing'])}. Open that project and import the walk there, "
                          "or ask its author for a file that includes the code")

    made_walks = not walks.exists()
    walks.mkdir(exist_ok=True)
    staging = walks / f".codewalk-import-{secrets.token_hex(6)}"      # as deep as the real folder: relative paths mean the same
    try:
        staging.mkdir()
        walk["project"]["root"] = root
        script = staging / manifest["walk"]["file"]
        script.write_text(json.dumps(walk, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        for member, content in data.items():
            if member.startswith(("walk/assets/", "walk/audio/")):
                target = staging / member[len("walk/"):]
            elif root == "code" and member.startswith(("code/", "LICENSES/")):
                target = staging / member
            else:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        if clips:
            (staging / "audio" / "clips.json").write_text(json.dumps({"voice": manifest["audio"]["voice"], "clips": clips}, indent=1) + "\n", encoding="utf-8")
        checked = codewalk.validate(codewalk.load_script(script), staging)
        if checked["status"] != "PASS":
            raise BundleError(("The code in this project has changed too much since the walk was made: " if info["different"] else "The walk in this file has problems: ")
                              + _problems(checked["findings"]) + (". Ask its author for a file that includes the code" if info["different"] else ""))
        if replace and not check:
            now = _swap(walks, name, staging, replace)
            return {**info, "already": False, "walk": str(walks / name / script.name), "folder": f"walks/{name}", "code": code, "replacedTo": now}
        for attempt in range(10):                        # again if Windows still holds a file, or another import took the name
            target = next(t for t in (walks / n for n in (name, f"{name}-v{info['version']}", *(f"{name}-v{info['version']}-{i}" for i in range(2, 1000)))) if not os.path.lexists(t))
            result = {**info, "already": False, "walk": str(target / script.name), "folder": f"walks/{target.name}", "code": code}
            if check:
                return result
            try:
                _rename(staging, target)
                return result
            except OSError:
                if attempt == 9:
                    raise
                time.sleep(0.3)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if made_walks and (check or not any(walks.iterdir())):
            try:
                walks.rmdir()
            except OSError:
                pass


# ----------------------------------------------------------------------------- command line

def cmd_pack(a):
    if not a.out and not a.check:
        raise BundleError("give --out <file>, or --check to see what it would hold")
    print(json.dumps(pack(a.script, None if a.check else a.out, a.project_root, a.voice, a.audio or a.make_audio or a.new_audio, a.make_audio, a.with_code, a.force, a.new_audio, a.progress_file),
                     indent=1, ensure_ascii=False), flush=True)
    return 0


def cmd_import(a):
    print(json.dumps(import_walk(a.file, a.project, a.check, a.expect, a.replace), indent=1, ensure_ascii=False), flush=True)
    return 0


def add_parser(sub, voices):
    p = sub.add_parser("pack", help="write one file with a walk, its diagrams and, if you want, its recordings and code, for someone else")
    p.add_argument("--script", required=True); p.add_argument("--out"); p.add_argument("--project-root")
    p.add_argument("--voice", choices=voices, help="whose recordings (default: the ones that came with the walk, else the first voice)")
    p.add_argument("--audio", action="store_true", help="include the voice recordings that exist. Azure: only recordings made with a paid key may be shared")
    p.add_argument("--make-audio", action="store_true", help="also record the phrases that have none yet (sends their text to Azure Speech)")
    p.add_argument("--new-audio", action="store_true", help="record every phrase again, for example with a paid key after a free one")
    p.add_argument("--with-code", action="store_true", help="include the code files the walk shows; only if you may share them")
    p.add_argument("--progress-file", help="a file that says how far the recording is: {done, total, leftSec}")
    p.add_argument("--force", action="store_true", help="replace --out if it exists"); p.add_argument("--check", action="store_true", help="write nothing; say what the file would hold")
    p.set_defaults(fn=cmd_pack)
    i = sub.add_parser("import", help="add a walk file from someone else to a project (walks/<id>/)")
    i.add_argument("--file", required=True); i.add_argument("--project", required=True, help="the project's folder")
    i.add_argument("--check", action="store_true", help="add nothing; say what would happen")
    i.add_argument("--expect", help="the sha256 that --check gave: refuse the file if it has changed since")
    i.add_argument("--replace", metavar="TOKEN", help="the token of `existing` in the --check answer: move the old walk of that name to walks/.replaced/ and put this one in its place. Refused if it has changed since")
    i.set_defaults(fn=cmd_import)
