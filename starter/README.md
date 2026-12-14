# Codewalk starter kit

Codewalk walks you through a codebase one phrase at a time.
It shows the matching source and diagrams as you go.
Listen with optional narration or read the captions.

## Play the sample in IDEA

1. Open the assembled starter folder as a project. In an installed Codewalk plugin you can also use **Open Sample Walk** to copy and open it.
2. Open **View → Tool Windows → Codewalk**. Choose **codewalk: the design…**, then click **Start** and **Play**. Its second chapter is a short tour of the panel and its settings.
3. Try a diagram box to jump to linked code. **Ask** submits a question to your configured helper. **Go deeper** uses your configured Go deeper session. **Discuss** pauses the walk and asks what should change: an agent writes a new version, and you go on from the same place.

You need Python 3.10 or later. Configure the interpreter through **⚙ → Settings → Tools → Codewalk** if detection misses it. Captions work without an account. For narration, optionally configure your own Azure Speech F0 key there. For answers or walk generation, optionally configure a signed-in Codex CLI or Claude Code.

The assembled kit keeps the example code in `sample-source/` and its walk in `walks/codewalk-design/`. The plugin supplies the engine. When browsing the source repository's `starter/` folder, use **Open Sample Walk** in the plugin to get the assembled example.

## Next steps

- [Get the Codewalk repository](get/codewalk.md)
- [Download Apache Ignite and play its thin-client walk](get/ignite.md)
- [Download MarketStore and play its walks](get/marketstore.md)
- [Generate a walk for a project](generate/GENERAL.md)

Or point your AI session to [AGENTS.md](AGENTS.md) and say “Set up Codewalk.”
