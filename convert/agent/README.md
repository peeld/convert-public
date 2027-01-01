# convert/agent: everything AI

How an AI writes ops for a person, in the words of `../../AGENTS.md` (read its "Words" section
first: an **op** is an operation definition, its **args** are its command line, a **tool** is a
program, and the calls an AI can make are **actions**). The op format itself (schema 1) is
AGENTS.md section 2.1; this page covers what is AI-specific.

Everything AI lives in `convert/agent/`. It may use `engine/`; `engine/`, `ops/` and `media/`
never import it.

```
agent/
  README.md          this page
  guide.py           the text an agent reads: instructions(), guide(), describe_rules(); the app's name from convert.host
  actions.py         the calls an AI can make, and the limits on them
  trial.py           sample file + trial run, built on engine.run.run_job with a timeout
  keystore.py        DPAPI / 0600 secret storage, shared by describe and cloud
  mcp/server.py      MCP protocol (JSON-RPC), HTTP on 127.0.0.1 and stdio. Standard library only
  mcp/service.py     on/off, port, secret, the per-app connect snippets
  describe/loop.py   the "Make an operation" agent loop (no Qt)
  describe/model.py  model clients: CloudModel (Peel's hosted service), AnthropicModel (own key)
  describe/settings.py  which AI to use (source), the person's API key and model name
  cloud/auth.py      reads the license file and signs requests with the machine secret
  cloud/client.py    cloud API client
  ui/connect.py      the "Local AI Connection" window, the AI menu, the folder watcher
  ui/describe.py     the "Make an operation" window, with the choice of AI
  ui/anthropic_connect.py  the "Connect to Anthropic" window (key and model only)
```

## MCP: a person's own AI app writing their ops

The app can run a small MCP server so a person's own AI app (Claude Code, Cursor, ...) can write
ops for them. It is off until the person turns it on in **AI > Local AI Connection...** (or the
**Connect AI...** button next to Reload), which also shows the text to paste into each AI app.

- **Transport:** Streamable HTTP on `127.0.0.1` only, URL `http://127.0.0.1:<port>/mcp/<secret>`.
  The secret and port are in `<user data>/agent.json`. Host and Origin are checked, so a web page
  in the person's browser cannot talk to it. Without the app, `python -m convert.agent.mcp.server`
  speaks stdio (same actions).
- **Actions** (`actions.ACTIONS`; the in-app agent gets `actions.AGENT_ACTIONS`): `get_authoring_guide`, `list_ops`, `get_op`, `list_tools`, `tool_capabilities`,
  `validate_op`, `test_op`, `save_op`, `delete_op`. (MCP calls these "tools"; in this code base
  they are actions, and "tool" means a program.)
- **What an agent may do** is enforced in `agent/actions.py`, not in the prompt: JSON definitions
  only (no `class`, no `.py`), schema 1 with the same checks as `engine/check.py`, only tools in
  `tools.json` that are not `bundled_with` another, no `-y` / `-progress` style flags, no absolute
  or `..` paths in args, never replace a shipped id or one the person wrote by hand. AI-written ops
  may declare args. `test_op` runs on a generated sample (or a given file, read only) in a temp
  folder.
- **Where files go:** `<user data>/userPython/ops/ai/<id>.json`, one file per op, on that person's
  computer only. They are personal: nothing here assumes they are committed, pushed or
  contributed. The app polls the folder every 2 seconds and reloads when it changes, so a saved op
  shows up without pressing Reload. `actions.ai_dir()` is that folder; anything else under
  `userPython/ops/` counts as the person's own.
- **Changing the actions or the guide:** edit `agent/actions.py` / `agent/guide.py`. If an op rule
  changes (a new forbidden flag, a new field), change it in the checks and in the guide together,
  and add a case to `tests/agent/test_actions.py`.
- **Tests:** `tests/agent/` uses a fake ffmpeg and needs no app. The Qt windows are not unit
  tested; check them by hand (AI menu, turn on, copy a snippet, save an op from an agent).

## Make an operation (in-app agent)

The person types what they want. `agent.describe.loop.Session` runs a model
(`agent.describe.model.CloudModel` or `AnthropicModel`) with `actions.AGENT_ACTIONS`: the read and test actions
plus `propose_op`. It has no save or delete, so only the Add button in `agent/ui/describe.py`
writes a file (through `save_op`, which re-checks everything). `propose_op` refuses a definition
that has not passed `test_op` in this session. `input_path` is removed from action arguments so
the model cannot read the person's files. The system prompt is `guide.describe_rules()`.

- Events from the loop: status, message, question, proposal, error, done. The UI receives them on a
  Qt Signal from the worker thread. Never touch widgets from the thread.
- The key is stored through `agent/keystore.py` in `describe.key`. The model name is editable
  because model names change (`describe.settings.DEFAULT_MODEL`).
- **Which model:** by default `CloudModel` sends each request to Peel's hosted AI service,
  `POST https://asgi.peeldev.com/v1/describe` (repo `web-gateway`; `PEEL_AI_URL` overrides), signed
  in with the license's cloud token (see "Cloud sign-in"). The license needs the `hosted_agent`
  entitlement; the service holds the Anthropic key and a daily allowance per license. Actions still
  run on the person's PC; only the model call goes through the service. The person can pick their
  own Anthropic key instead in the window (`describe.settings` `source: "own_key"`).
- **Changing `describe_rules()` or `AGENT_ACTIONS`:** the service only accepts prompts it knows, by
  fingerprint (`describe.model.prompt_fingerprint`). The app's name is part of the text, so each app
  has its own fingerprint. Before releasing such a change, import the new prompt in `web-gateway`
  (`tools/import_prompt.py`), commit and deploy it; otherwise the app gets `unknown_prompt` (shown
  as "update needed").
- `describe-usage.jsonl` records token counts per request, never the text.
- Tests: `tests/agent/test_describe.py` (scripted fake model, local fake HTTP server). Real-model
  quality is measured with `tools/measure_describe.py` and `tools/describe_prompts.txt` (needs a
  key).
- To add another provider, write a class with `complete(system, messages, tools, cancel)` returning
  `model.Reply`. The loop does not change.

## Cloud sign-in

`agent.cloud.auth.load_credentials()` decrypts the C++ license store (`license.dat` in the local
app data folder: JSON `product_slug`, `machine_secret`, `offline_jwt`) through `agent/keystore.py`.
The machine id hash comes from the offline JWT's `machine` claim, so nothing is measured again.
`agent.cloud.client.CloudClient.sign_in()` POSTs to `/api/licensing/cloud-token/` with HMAC
headers (the same message as machine-checkin, without the NIC list) and gets a 15 minute token.
`token()` renews it a minute before it expires. Tokens stay in memory. The Connect window has a
"Connect / Sign In" row that runs a sign-in check on a worker thread.

The server side is in the `web` project: `licensing/cloud_token.py` (token and JWKS endpoints,
`ProductEntitlement` model) and the `cloud` module (`/api/cloud/v1/status`, `/me`). Set
`PEEL_CLOUD_URL` to point the app at a dev server. Tests: `tests/agent/test_cloud.py` (fake
server).

## Rules for this folder

- No PeelCore. Qt only in `ui/`. Nothing in `engine/`, `ops/` or `media/` imports from here
  (`tests/test_imports.py`).
- No app names: the running app's name comes from `convert.host` (`guide.app_name()`,
  `guide.app_slug()`). A constant that must keep one says "names the app on purpose".
- An op rule lives in two places that change together: the check in `actions.py` and the text
  in `guide.py`. Add a case to `tests/agent/test_actions.py` for each.
