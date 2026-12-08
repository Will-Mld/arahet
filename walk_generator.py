"""Writes a new walk for a project with a coding agent (Codex CLI or Claude Code), from the command line.

    python3 codewalk.py generate --project <dir> [--request <file.md>] [--with codex|claude] [--model M] [--effort E]
                                 [--name N] [--print-prompt]

It does exactly what "New walk" in the IntelliJ plugin does: Codewalk's creation prompt (prompts/create-walk.md) with
the request's purpose, depth and plan filled in, this machine's commands, an "unattended run" block and the accuracy
rules (prompts/accuracy-addendum.md); the agent writes walks/<name>/ in the project; the walk is validated after.
The prompt text is the same as the plugin's (dev.arahet.idea.core.WalkGenerator.prompt; a build check compares them).

A request file holds the fields of the plugin's dialog, each optional:
    Name: ignite-thin-client
    Purpose: who will listen and what they should get from it
    Depth: how long and how deep
    Plan:
    1. first part
    2. second part
Standard library only.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_PURPOSE = "A developer new to this project: understand what it does, how it is built and run, and where to start reading."
DEFAULT_DEPTH = "About 15 minutes; every main module, smaller parts only briefly."
WINDOWS = os.name == "nt"


def slug(name: str | None) -> str:
    s = re.sub(r"^-+|-+$", "", re.sub(r"[^a-z0-9]+", "-", (name or "").lower()))
    if len(s) > 48:
        s = re.sub(r"-+$", "", s[:48])
    return "walk" if len(s) < 2 else s


def body(create_walk_md: str) -> str:
    """The prompt part of create-walk.md: everything after its first '---' line."""
    t = create_walk_md.replace("\r\n", "\n")
    i = t.find("\n---\n")
    return (t if i < 0 else t[t.index("\n", i + 1) + 1:]).strip()


def read_request(path: Path) -> dict:
    """Name / Purpose / Depth / Plan from a request file (a field may span lines until the next field)."""
    fields: dict[str, list[str]] = {}
    current = None
    for line in path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").split("\n"):   # review M09: a BOM is fine
        m = re.match(r"^\s*(Name|Purpose|Depth|Plan)\s*:\s*(.*)$", line, re.I)
        if m:
            current = m.group(1).lower()
            fields[current] = [m.group(2)] if m.group(2).strip() else []
        elif current and not line.lstrip().startswith("#"):
            fields[current].append(line)
    out = {k: "\n".join(v).strip() for k, v in fields.items()}
    if "plan" in out:   # from the first numbered item on; a wrapped item keeps its continuation lines (review M09)
        lines = out["plan"].split("\n")
        first = next((i for i, l in enumerate(lines) if re.match(r"^\s*\d+\.", l)), len(lines))
        out["plan"] = "\n".join(l.rstrip() for l in lines[first:] if l.strip()).strip()
    return out


def _quote(s: str) -> str:
    return '"' + s + '"' if " " in s else s


# The Java options in the agent's own PlantUML command, quoted: Windows PowerShell (where Codex runs commands) splits an
# unquoted -Djava.awt.headless=true at the first dot ("Could not find or load main class .awt.headless=true"). Quotes are
# fine in PowerShell, cmd.exe and sh. SANDBOX as in render(): no local includes or URLs. As the plugin's WalkGenerator.
RENDER_OPTIONS = '"-Djava.awt.headless=true" "-DPLANTUML_SECURITY_PROFILE=SANDBOX"'

# How a .cmd/.bat CLI is started (as the plugin's AnswerCli.CMD_PREFIX). /d: no AutoRun commands; "call": the command line
# never starts with a quote. With a plain "cmd.exe /c", a quoted program path plus any other quoted argument (both have
# spaces when the Windows user name has one) makes cmd.exe strip the first and the last quote and fail. call reads the
# line a second time, which is safe because check_cmd_safe refuses % ^ and quotes.
CMD_PREFIX = ["cmd.exe", "/d", "/c", "call"]


def _call(command_line: str) -> str:
    return "& " + command_line if WINDOWS and command_line.startswith('"') else command_line


def prompt(template: str, addendum: str | None, *, project_root: str, engine_dir: str, python: str, walk_name: str,
           purpose: str | None, depth: str | None, plan: str | None, java: str | None = None,
           plantuml_jar: str | None = None, can_run: bool = True) -> str:
    """The full prompt, as the plugin's WalkGenerator.prompt(template, isDefault=true, …) builds it."""
    engine = Path(engine_dir)
    blank = lambda v: v is None or not v.strip()
    p = body(template)
    walk_file = f"walks/{walk_name}/{walk_name}.walk.json"
    py = _quote(python) + " " + _quote(str(engine / "codewalk.py"))
    p = re.sub(r"`<who will listen[^`]*>`", lambda _: DEFAULT_PURPOSE if blank(purpose) else purpose.strip(), p)
    p = re.sub(r"`<for example:[^`]*>`", lambda _: DEFAULT_DEPTH if blank(depth) else depth.strip(), p)
    if not blank(plan):
        p = re.sub(r"(\*\*Plan\*\*[^\n]*\n)(?:\d+\..*\n?)+", lambda _: "**Plan** (one chapter per part):\n" + plan.strip() + "\n", p, count=1)
    example = engine / "examples" / "codewalk-design.walk.json"
    if not example.is_file():
        example = engine / "walks" / "codewalk-design" / "codewalk-design.walk.json"
    p = p.replace("a complete example is\n  `walks/marketstore/marketstore.walk.json`", f"a complete example is\n  `{example}`")
    p = p.replace("a complete example is `walks/marketstore/marketstore.walk.json`", f"a complete example is `{example}`")
    p = (p.replace("`<project path>`", f"`{project_root}`").replace("<project path>", project_root)
          .replace("`<codewalk path>`", f"`{engine_dir}`").replace("<codewalk path>", engine_dir)
          .replace("walks/<name>/<name>.walk.json", walk_file).replace("walks/<name>/", f"walks/{walk_name}/")
          .replace("<name>", walk_name)
          .replace("python3 codewalk.py", py)
          .replace("in `prompts/accuracy-addendum.md` (attach that text to this request)", "at the end of this prompt")
          .replace("`prompts/accuracy-addendum.md`", "the accuracy rules below")
          .replace("`prompts/review-walk.md`", f"`{engine / 'prompts' / 'review-walk.md'}`")
          .replace("`prompts/discuss-and-amend.md`", f"`{engine / 'prompts' / 'discuss-and-amend.md'}`"))
    if plantuml_jar is None or java is None:
        render = "PlantUML is not available on this machine: write the .puml sources, leave `svg` out of `diagrams`, and say so in your report."
    else:
        render = ("Render diagrams with: " + _call(_quote(java) + " " + RENDER_OPTIONS + " -jar " + _quote(plantuml_jar)
                  + f" -tsvg -o svg walks/{walk_name}/assets/*.puml") + "  (run it in the project root).")
    p = p.replace("(`java -jar plantuml.jar -tsvg -o svg assets/*.puml`)", "(see \"This machine\" below)")
    out = [p, "\n\n---\n\n## This machine (filled in by Codewalk)\n",
           f"- Project root (your working folder): `{project_root}`\n",
           f"- Codewalk engine (read-only; read `walk_schema.py` for the exact format): `{engine_dir}`\n",
           f"- Write the walk to `{walk_file}` and its diagrams to `walks/{walk_name}/assets/`.\n"]
    if can_run:
        out += ["- Validate with: " + _call(py + " validate --script " + _quote(walk_file) + " --project-root " + _quote(project_root)) + "\n",
                "- " + render + "\n",
                "- Windows: use the commands above as they are (PowerShell: keep the leading `&`); there is no `python3`, `java` or WSL on the PATH.\n\n" if WINDOWS else "\n"]
    else:
        out += ["- **This run has no shell: you cannot run any command.** Skip every step that runs one (validate, render, outline). ",
                f"Write the walk JSON and the PlantUML sources (`walks/{walk_name}/assets/<diagram>.puml`); in `diagrams`, set `svg` to ",
                "`assets/svg/<diagram>.svg`. The IDE renders the diagrams and validates the walk after you finish, so follow `walk_schema.py` exactly.\n\n"]
    out += ["## Unattended run\nNobody can answer questions or approve steps during this run. Do every step yourself, ",
            "including the independent review (re-read the walk against the code as a reviewer would) and fixing its findings. ",
            f"Do not play or serve the walk; the user plays it in the IDE. Change nothing outside `walks/{walk_name}/`. ",
            "End with a short report: the walk file, the validation result, the number of chapters and phrases, and what you did not verify.\n"]
    if addendum and addendum.strip():
        out += ["\n---\n\n## Accuracy rules (prompts/accuracy-addendum.md)\n\n",
                addendum.replace("\r\n", "\n").strip().replace("walks/<name>/", f"walks/{walk_name}/").replace("<name>", walk_name)
                .replace("<project path>", project_root).replace("python3 codewalk.py", py) + "\n"]
    return "".join(out)


CMD_UNSAFE = re.compile(r'["%!^&|<>\x00-\x1f\x7f]')


def check_cmd_safe(cmd: list[str]) -> None:
    """cmd.exe re-reads its command line: refuse what it would interpret (as the plugin's AnswerCli.checkCmdSafe)."""
    # The program path too: list2cmdline leaves a path without spaces unquoted, so & | < > in it would split the
    # command line, and "call" reads the line a second time (% ^). As the plugin's AnswerCli.checkCmdSafe.
    exe = cmd[len(CMD_PREFIX)]
    if CMD_UNSAFE.search(exe):
        raise ValueError(f'The program path "{exe}" can\'t be run through cmd.exe: avoid " % ! ^ & | < > in it')
    for arg in cmd[len(CMD_PREFIX) + 1:]:
        if not arg or CMD_UNSAFE.search(arg):
            raise ValueError(f'"{arg}" can\'t be passed safely to a .cmd program: avoid " % ! ^ & | < > (or give --exe the .exe)')


def command(kind: str, exe: str, model: str | None, effort: str | None, project: Path, last_message: Path) -> list[str]:
    """The agent CLI command line (the prompt goes in on stdin), as the plugin's WalkGenerator.command builds it."""
    cmd = [*CMD_PREFIX, exe] if exe.lower().endswith((".cmd", ".bat")) else [exe]
    if kind == "claude":
        cmd += ["-p", "--output-format", "text", "--permission-mode", "acceptEdits",
                "--tools", "Read,Grep,Glob,Write,Edit", "--allowedTools", "Read,Grep,Glob,Write,Edit",
                "--strict-mcp-config", "--setting-sources", "user"]
        if model and model.strip():
            cmd += ["--model", model.strip()]
    else:
        cmd += ["exec", "--skip-git-repo-check", "-s", "workspace-write", "-C", str(project)]
        if model and model.strip():
            cmd += ["-m", model.strip()]
        if effort and effort.strip():
            cmd += ["-c", "model_reasoning_effort=" + re.sub(r"[^a-z]", "", effort.strip().lower())]
        cmd += ["-o", str(last_message), "-"]
    if cmd[0] == "cmd.exe":
        check_cmd_safe(cmd)
    return cmd


def render(java: str, plantuml_jar: str, walk_dir: Path) -> tuple[bool, str]:
    """Every PlantUML source (assets/*.puml) -> assets/svg/; as the plugin's WalkGenerator.render. Returns (ok, note).

    Every diagram, also those the agent drew itself: for a broken diagram (or a refused include) PlantUML still writes
    an SVG, which shows the error, and exits 200. Such a walk would validate, so this is not ok."""
    assets = walk_dir / "assets"
    todo = sorted(str(f) for f in assets.glob("*.puml")) if assets.is_dir() else []
    if not todo:
        return True, "no diagram sources"
    try:
        # SANDBOX: the agent-written diagrams may not include local files or URLs (PlantUML's own library still works)
        r = subprocess.run([java, "-Xmx512m", "-Djava.awt.headless=true", "-DPLANTUML_SECURITY_PROFILE=SANDBOX", "-jar", plantuml_jar, "-tsvg", "-o", "svg", *todo],
                           cwd=assets, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, encoding="utf-8", errors="replace", timeout=180)
    except subprocess.TimeoutExpired:
        return False, "rendering timed out"
    except OSError as e:
        return False, f"rendering failed: {e}"
    if r.returncode == 0:
        return True, f"rendered {len(todo)} diagram(s)"
    return False, plantuml_errors(r.stdout, r.returncode)


def plantuml_errors(output: str | None, code: int) -> str:
    """PlantUML prints "Error line 3 in file: <path>" for each diagram it could not draw."""
    bad = []
    for line, path in re.findall(r"Error line (\d+) in file: (.+)", output or ""):
        name = re.split(r"[\\/]", path.strip())[-1]
        bad.append(f"{name} (line {line})")
    return "PlantUML found errors in " + ", ".join(bad) if bad else f"PlantUML could not draw every diagram (exit {code})"


def run(a) -> int:
    """codewalk.py generate."""
    engine = Path(__file__).resolve().parent
    project = Path(a.project).resolve()
    if not project.is_dir():
        print(f"no such project folder: {project}", file=sys.stderr)
        return 2
    req = read_request(Path(a.request)) if a.request else {}
    name = slug(a.name or req.get("name") or "overview")
    template = (engine / "prompts" / "create-walk.md").read_text(encoding="utf-8")
    addendum_file = engine / "prompts" / "accuracy-addendum.md"
    addendum = addendum_file.read_text(encoding="utf-8") if addendum_file.is_file() else None
    kind = a.with_
    text = prompt(template, addendum, project_root=str(project), engine_dir=str(engine), python=a.python or sys.executable,
                  walk_name=name, purpose=req.get("purpose"), depth=req.get("depth"), plan=req.get("plan"),
                  java=a.java, plantuml_jar=a.plantuml_jar, can_run=(kind == "codex"))
    if a.print_prompt:
        sys.stdout.flush()
        sys.stdout.buffer.write(text.encode("utf-8"))   # exact bytes: no CRLF or code-page translation on Windows
        sys.stdout.buffer.flush()
        return 0
    plantuml = bool(a.java and a.plantuml_jar and Path(a.plantuml_jar).is_file())
    if kind == "claude" and not plantuml:   # review M01: its diagrams can only be rendered afterwards, here
        print("Claude Code has no shell in this run, so its diagrams are rendered after it finishes: pass --java <java> "
              "and --plantuml-jar <plantuml.jar>, or use --with codex.", file=sys.stderr)
        return 2
    target = project / "walks" / name
    if target.exists() and any(target.iterdir()):
        print(f"{target} already exists: pick another --name or move it away", file=sys.stderr)
        return 2
    exe = a.exe or shutil.which(kind) or shutil.which(kind + ".cmd") or kind
    logs = project / ".codewalk" / "generate"
    logs.mkdir(parents=True, exist_ok=True)
    last = logs / f"{name}.report.md"
    try:
        cmd = command(kind, exe, a.model, a.effort, project, last)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    print(f"Writing walks/{name}/ with {kind} (this takes 10-40 minutes); log: {logs / (name + '.log')}", flush=True)
    try:
        with open(logs / f"{name}.log", "w", encoding="utf-8") as log:
            r = subprocess.run(cmd, cwd=project, input=text, text=True, encoding="utf-8", stdout=log, stderr=subprocess.STDOUT)
    except OSError as e:                    # e.g. the CLI is not installed or not on PATH
        print(f"Could not start {kind} ({exe}): {e.strerror or e}. Install it and sign in, or give its path with --exe.",
              file=sys.stderr)
        return 2
    walk_file = target / f"{name}.walk.json"
    if r.returncode != 0 or not walk_file.is_file():
        print(f"{kind} ended with code {r.returncode}; no walk at {walk_file}. See the log.", file=sys.stderr)
        return 1
    drawn = True
    if plantuml:
        drawn, note = render(a.java, a.plantuml_jar, target)
        print("Diagrams: " + note, flush=True)
    v = subprocess.run([sys.executable, "-X", "utf8", "-E", "-s", "-B", str(engine / "codewalk.py"), "validate",
                        "--script", str(walk_file), "--project-root", str(project)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(v.stdout[-1500:])
    if v.returncode != 0:
        print(f"The walk is in {target} but did not validate: fix it (or move the folder away to generate again).", file=sys.stderr)
    if not drawn:
        print(f"The walk is in {target} but PlantUML could not draw all of its diagrams (see above; such an SVG shows the "
              f"error): fix those .puml files in {target / 'assets'} and render them again.", file=sys.stderr)
    return 0 if v.returncode == 0 and drawn else 1


def add_parser(sub) -> None:
    g = sub.add_parser("generate", help="write a new walk for a project with Codex CLI or Claude Code (as 'New walk' in the IDE)")
    g.add_argument("--project", required=True, help="the project folder the walk is about")
    g.add_argument("--request", help="request file: Name / Purpose / Depth / Plan (see walk_generator.py)")
    g.add_argument("--with", dest="with_", choices=["codex", "claude"], default="codex")
    g.add_argument("--model"); g.add_argument("--effort", help="Codex reasoning effort, e.g. low or medium")
    g.add_argument("--name", help="walk name (folder walks/<name>/); default: the request's Name or 'overview'")
    g.add_argument("--exe", help="path of the codex or claude command, if not on the PATH")
    g.add_argument("--python", help="the Python the agent should use for validation (default: this one)")
    g.add_argument("--java", help="Java for PlantUML (needed with --with claude)")
    g.add_argument("--plantuml-jar", dest="plantuml_jar", help="plantuml.jar: renders the walk's diagrams before validation")
    g.add_argument("--print-prompt", action="store_true", help="print the prompt and stop (no agent run)")
    g.set_defaults(fn=run)
