# Set up Codewalk with an AI session

Ask which setup the user wants unless they already told you.

1. Play the bundled sample.
2. Get the Codewalk repository.
3. Get Apache Ignite, MarketStore, or both and use their included walks.
4. Prepare a walk for their own project.

Start with facts. Identify the starter folder, Python version, and existing repository without reading credentials. If the Codewalk repository is present, run `python3 bootstrap.py check --json` from its root and summarize what is ready. On Windows use `python` if that is the Python 3.10+ command.

Before each download or action that changes the user's machine, ask for approval. Give the exact command, destination, and purpose and wait for an answer. This includes clones, demo downloads, installing tools or plugins, generating output files, starting services, and changing settings. Inspect existing copies first so verified downloads can be reused. Never read, copy, print, or transmit keys. Never send project code to a remote service. For optional voice, tell the user where to configure their own Azure F0 key in IDEA. Leave credential entry to them.

- **Sample**. Check that the assembled starter has `sample-source/` and `walks/codewalk-design/`. If it does, instruct the user to open that folder in IDEA, open **Codewalk**, select **codewalk: the design…**, and click **Start → Play**. If it is the docs-only folder, instruct the user to choose **Open Sample Walk** from the installed plugin. The agent cannot click in IDEA.
- **Repository**. Follow [get/codewalk.md](get/codewalk.md). Once the repository is there, run `python3 bootstrap.py check --json`.
- **Demos**. Follow [Ignite](get/ignite.md) or [MarketStore](get/marketstore.md). Use the bootstrap command there after approval. Run every listed `python3 codewalk.py validate --script …` for the chosen demo and report each result. Stop at a failed check and report its finding.
- **Own project**. Confirm the purpose, audience, depth, and must-cover parts. Follow [generate/GENERAL.md](generate/GENERAL.md) to prepare a request. With approval, save it and check it locally with `--print-prompt`. Explain that the user can run the generation command or use **＋ New walk** with the provider they authorize. Once generated, validate the walk locally.

Finish with exact paths, the validation result, and what the user should click in IDEA. For a demo, tell them to open the Codewalk checkout in IDEA, choose the demo's walk in the Codewalk panel, and click **Start → Play**. For a newly generated walk, tell them to open its owning project, refresh the walk list, choose the walk, and click **Start → Play**.
