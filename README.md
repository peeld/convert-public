# convert-public

The file operations of the Peel apps: the `convert` package and its tests. An **op** is one
operation ("video to MP4 with ffmpeg"); `convert/ops/` holds the shipped ones, `convert/engine/`
loads, checks and runs them, `convert/media/` knows about files, `convert/ui/` has the shared
arg editor, `convert/agent/` is everything AI and `convert/update/` the self-updater. It runs in any app that mounts it
(PeelConvert, PeelPost) and asks the app what it needs through `convert/host.py`;
each app keeps its own window glue.

In PeelConvert's repo this is mounted as the `python/` submodule. Installed apps ship a
bundled copy and can fetch newer signed releases of this repo.

- `AGENTS.md` - how to add or change ops (for coding agents and people): the words, the
  layout, the definition format (schema 1) and the recipes
- `convert/agent/README.md` - the AI side: MCP actions, describe-an-operation, cloud sign-in
- `manifest.json` - version of this code and the host API levels it works with
- Tests run with plain Python against a fake PeelCore, no app build needed:

      python -m unittest discover -s tests -t .

Personal-only ops belong in the app's `userPython/ops/` folder, not here.

## AI-written ops

**AI > Connect an AI agent...** turns on a local MCP server and shows what to paste into Claude Code,
Cursor, VS Code, Claude Desktop or Codex so the AI can write, test and save operations for you. They
are saved in your own `userPython/ops/ai/` folder and stay on your computer. See
`convert/agent/README.md`.
