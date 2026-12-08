"""codewalk.py generate: a diagram PlantUML could not draw fails the run (its SVG would show the error, yet validate)."""
import argparse
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import walk_generator

PLANTUML_ERROR = "Error line 3 in file: {}\nSome diagram description contains errors\n"


class Render(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.walk = Path(temp.name) / "walks" / "t"
        (self.walk / "assets" / "svg").mkdir(parents=True)

    def fake_plantuml(self, code, output=""):
        calls = []
        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, code, stdout=output)
        return calls, patch.object(walk_generator.subprocess, "run", side_effect=run)

    def test_every_diagram_is_rendered_even_one_the_agent_already_drew(self):
        for n in ("a", "b"):
            (self.walk / "assets" / f"{n}.puml").write_text("@startuml\nA -> B\n@enduml\n", encoding="utf-8")
        (self.walk / "assets" / "svg" / "a.svg").write_text("<svg/>", encoding="utf-8")   # newer than its source
        calls, fake = self.fake_plantuml(0)
        with fake:
            self.assertEqual(walk_generator.render("java", "plantuml.jar", self.walk), (True, "rendered 2 diagram(s)"))
        self.assertEqual([Path(c).name for c in calls[0] if c.endswith(".puml")], ["a.puml", "b.puml"])
        self.assertIn("-DPLANTUML_SECURITY_PROFILE=SANDBOX", calls[0])

    def test_plantuml_error_is_not_ok_and_names_the_diagram(self):
        (self.walk / "assets" / "bad.puml").write_text("@startuml\nA -> : ((\n@enduml\n", encoding="utf-8")
        _, fake = self.fake_plantuml(200, PLANTUML_ERROR.format(self.walk / "assets" / "bad.puml"))
        with fake:
            self.assertEqual(walk_generator.render("java", "plantuml.jar", self.walk), (False, "PlantUML found errors in bad.puml (line 3)"))
        _, fake = self.fake_plantuml(1, "something else\n")
        with fake:
            self.assertEqual(walk_generator.render("java", "plantuml.jar", self.walk), (False, "PlantUML could not draw every diagram (exit 1)"))

    def test_windows_path_timeout_and_no_java(self):
        self.assertEqual(walk_generator.plantuml_errors(PLANTUML_ERROR.format(r"C:\x y\walks\t\assets\bad.puml"), 200),
                         "PlantUML found errors in bad.puml (line 3)")
        (self.walk / "assets" / "a.puml").write_text("@startuml\nA -> B\n@enduml\n", encoding="utf-8")
        with patch.object(walk_generator.subprocess, "run", side_effect=subprocess.TimeoutExpired("java", 180)):
            self.assertEqual(walk_generator.render("java", "plantuml.jar", self.walk), (False, "rendering timed out"))
        with patch.object(walk_generator.subprocess, "run", side_effect=FileNotFoundError(2, "No such file", "java")):
            self.assertFalse(walk_generator.render("java", "plantuml.jar", self.walk)[0])

    def test_no_sources_is_ok(self):
        self.assertEqual(walk_generator.render("java", "plantuml.jar", self.walk.parent / "none"), (True, "no diagram sources"))


class Run(unittest.TestCase):
    """generate end to end with the agent, PlantUML and validate faked: the exit code follows the diagrams too."""

    def generate(self, plantuml_code):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        project = Path(temp.name)
        jar = project / "plantuml.jar"
        jar.write_bytes(b"")
        def run(cmd, **kw):
            if cmd[0] == "java":
                return subprocess.CompletedProcess(cmd, plantuml_code, stdout=PLANTUML_ERROR.format(kw["cwd"] / "flow.puml") if plantuml_code else "")
            if "validate" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout='{"status": "PASS", "findings": []}', stderr="")
            walk = project / "walks" / "tour"                    # the agent: writes the walk and one diagram source
            (walk / "assets").mkdir(parents=True)
            (walk / "tour.walk.json").write_text("{}", encoding="utf-8")
            (walk / "assets" / "flow.puml").write_text("@startuml\nA -> : ((\n@enduml\n", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0)
        a = argparse.Namespace(project=str(project), request=None, name="tour", with_="claude", model=None, effort=None,
                               exe="claude", python=None, java="java", plantuml_jar=str(jar), print_prompt=False)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(walk_generator.subprocess, "run", side_effect=run), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = walk_generator.run(a)
        return code, out.getvalue(), err.getvalue()

    def test_valid_walk_with_a_broken_diagram_fails(self):
        code, out, err = self.generate(200)
        self.assertEqual(code, 1)
        self.assertIn("Diagrams: PlantUML found errors in flow.puml (line 3)", out)
        self.assertIn("could not draw all of its diagrams", err)

    def test_valid_walk_with_good_diagrams_succeeds(self):
        code, out, err = self.generate(0)
        self.assertEqual(code, 0, err)
        self.assertIn("Diagrams: rendered 1 diagram(s)", out)


class CommandLine(unittest.TestCase):
    """The agent's command line and its own PlantUML call, as in the plugin (review E3, F2)."""

    def test_cmd_programs_start_with_call_so_spaced_paths_work(self):
        exe = r"C:\Users\John Smith\AppData\Roaming\npm\codex.cmd"
        cmd = walk_generator.command("codex", exe, None, "high", Path(r"C:\My Projects\x"), Path(r"C:\Users\John Smith\t\o.txt"))
        self.assertEqual(cmd[:5], ["cmd.exe", "/d", "/c", "call", exe])
        self.assertIn("model_reasoning_effort=high", cmd)
        self.assertEqual(walk_generator.command("codex", "codex.exe", None, None, Path("/p"), Path("/o"))[0], "codex.exe")
        with self.assertRaises(ValueError):                      # call reads the line twice: no % in the program path
            walk_generator.command("codex", r"C:\100%\codex.cmd", None, None, Path("/p"), Path("/o"))
        with self.assertRaises(ValueError):                      # unquoted (no spaces), & would split the command line
            walk_generator.command("codex", r"C:\tools&archive\codex.cmd", None, None, Path("/p"), Path("/o"))
        with self.assertRaises(ValueError):
            walk_generator.command("claude", r"C:\n\claude.cmd", "x&calc", None, Path("/p"), Path("/o"))

    def test_the_agents_plantuml_call_quotes_its_java_options_and_uses_sandbox(self):
        p = walk_generator.prompt("Draw (`java -jar plantuml.jar -tsvg -o svg assets/*.puml`).", None, project_root=r"C:\p",
                                  engine_dir=r"C:\e", python="py", walk_name="tour", purpose=None, depth=None, plan=None,
                                  java=r"C:\Program Files\Java\bin\java.exe", plantuml_jar=r"C:\e\plantuml.jar")
        self.assertIn('"-Djava.awt.headless=true" "-DPLANTUML_SECURITY_PROFILE=SANDBOX" -jar', p)
        self.assertNotIn(" -Djava.awt.headless=true ", p)          # never unquoted: PowerShell splits it at the dot


if __name__ == "__main__":
    unittest.main()
