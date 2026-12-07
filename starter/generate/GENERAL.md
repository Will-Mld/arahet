# Generate a walk for your project

Write a Markdown request with fields named `Name:`, `Purpose:`, `Depth:`, and `Plan:`. Put the audience and learning goal in Purpose. Use one numbered line per chapter under Plan. Name the reference version, required workflows, and claims the agent should check.

In IDEA, open the source project. In the Codewalk panel click **＋ New walk**, choose a prompt, and enter the goal and audience. Configure your chosen Codex or Claude Code provider in **⚙ → Settings → Tools → Codewalk**. Review what the provider can access before authorizing generation.

From the Codewalk repository you can also run:

~~~sh
python3 codewalk.py generate --project <dir> --request <file.md> --with codex --name <walk-name>
~~~

Optional flags are `--model M` and `--effort E`. To draw the walk's diagrams, add `--java <java>` and `--plantuml-jar <plantuml.jar>` (PlantUML 1.2026.9 or later; the IDEA plugin ships one): without them a Codex walk comes out without diagrams. Use `--with claude` for Claude Code; it needs both flags, because its diagrams are drawn after it finishes. Add `--print-prompt` to inspect the combined prompt locally without a model call. Allow about 10–40 minutes for generation, depending on the repository and provider. The generated walk goes into the project's `walks/<name>/` folder; the agent's log and report go to `.codewalk/generate/<name>.log` and `<name>.report.md`.

The agent works in the project folder and can change any file there, although it is told to write only `walks/<name>/`. Run it on a clean git working tree or on a copy, and check `git status` afterwards.

Check the path printed by generation with `python3 codewalk.py validate --script <path-to-walk.json>`. Review the narration, source pointers, and diagram labels against the project before sharing. Refresh the Codewalk panel in the project's IDEA window and play the new walk.

## Example requests

From the Codewalk checkout, use its `starter/generate/` files with disposable copies of the sources from [Ignite](../get/ignite.md) or [MarketStore](../get/marketstore.md). Replace the project paths below with your copies. If you have the assembled kit elsewhere, use the absolute paths of its request files.

~~~sh
python3 codewalk.py generate --project <ignite-copy> --request starter/generate/ignite-thin-client.request.md --with codex --name ignite-thin-client
python3 codewalk.py generate --project <marketstore-copy> --request starter/generate/marketstore.request.md --with codex --name marketstore
~~~
