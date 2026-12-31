# AGENTS.md — convert-public: editing and adding operations

This file is for coding agents changing the file operations Peel apps offer: adding a
conversion, changing an existing one, adding a tool other than ffmpeg, or adding
a new kind of Op. Read it before you touch `convert/`.

This repository (`convert-public`) holds the file operations every Peel app that
offers them loads. PeelConvert is a thin window over it; other apps (PeelPost) add
its operations to their own menus. It never knows which app runs it: it asks
`convert/host.py`, which asks the app (§1.1). In PeelConvert's source tree it is
mounted at `python/`; in an install it is part of the `scripts/` folder.
PeelConvert's window glue (`convert_startup.py`, `convert_controller.py`) lives
in PeelConvert's repo (`app_python/`), not here.
Paths below are relative to this repository's root. Build, packaging and release of
the app are covered in the app repo's `README.md`; the work framework (Op, Pipeline,
executor) is described in its `Work Framework.md` and `core/cpp/work/README.md`.
This file covers only the conversion system that sits on top of them.

## Where your change goes

| You want | Do this |
|---|---|
| An operation only for you | Put it in the app's user folder, `%APPDATA%\<app>\` (it survives updates and re-installs), press **Reload** in the app. |
| An operation for everyone | Work in a clone of this repo, add the conversion and tests, open a pull request (see `CONTRIBUTING.md`). Every PR is reviewed by the maintainer. |
| A C++ or binding change | Needs the app repository and a new installer; this repo cannot carry it. |

User-folder locations (`<app>` is the app running the operations, e.g. `PeelConvert`;
`convert.host.user_data_dir()` gives the folder):

| What | Where |
|---|---|
| conversions (`*.json`, `*.py`) | `%APPDATA%\<app>\userPython\conversions\` |
| tool definitions / downloads | `%APPDATA%\<app>\tools.json` |
| path to a tool you already have | `%APPDATA%\<app>\settings.json` → `{"tools": {"<name>": "C:/path/tool.exe"}}` |

Never edit the installed `scripts/` folder: updates and re-installs replace it.
Recipe A (§4) and the `.py` part of §4.1 work from the user folder. Recipes B
(§5, until its refactor has shipped) and C (§6), and any C++ change, need the
source repositories.

---

## 1. The big picture

Every Peel app is a Qt/C++ app with an embedded Python. PeelConvert is the
example here; the split is strict:

| Side | Owns | Knows nothing about |
|---|---|---|
| C++ (`src/`) | the window, the queue table, the `work::Pipeline`, the `work::StepExecutor` that runs it, the Op info window | conversions, tools, ffmpeg, output-path rules |
| Python (`convert/`) | conversion definitions, tool lookup and download, output-path rules, the Op subclasses that do the work | widgets (it only calls the panel's public methods) |

The C++ panel emits signals ("files were added", "Start was clicked"); a Python
`Controller` listens, creates Ops and adds them to the panel's Pipeline; the
executor (driven by the Qt event loop) calls each Op's `start()`; the Op runs
the tool on a worker thread and reports progress, logs and its final state back
through thread-safe Op methods; the table follows the Pipeline automatically.

```
 ConvertPanel (C++)                      Controller (PeelConvert's app_python/convert_controller.py)
 ───────────────────                     ──────────────────────────────────
 filesAdded(paths, conversionId) ──────► add_files: one ConvertOp per file,
                                          pipeline.addOp(op)
 outputDirChanged(text) ───────────────► assign_outputs: recompute "output"
 startClicked(outputDir) ──────────────► start: create folders, panel.run()
 installToolRequested() ───────────────► install_tool: queue InstallToolOp
 reloadRequested() ────────────────────► reload: re-scan conversion folders
 queueIdle() ──────────────────────────► queue_idle: revalidate, refresh notice

 work::StepExecutor ── op.start(inputs, upstream) ──► ConvertOp / InstallToolOp
                                                      (convert/ops.py)
 table / log / info window ◄── setProgress, setStatus, log, complete/fail/acknowledgeCancel
```

### 1.1 How Python gets loaded

1. `src/main.cpp` creates `MainWindow` (which contains a `ConvertPanel`) and calls
   `appPythonStart()` in `src/appPython.cpp`.
2. `appPythonStart()` fills a config for core's Python host
   (`core/cpp/pythonhost/pythonHost.h`): the built-in modules, **`PeelCore` first**,
   then `convertapp` (it uses PeelCore's types). The host adds `_peelhost`, picks
   which copy of this repo to load (bundled, a signed update, a developer folder or
   `--python-dir`, put ahead of the app's own folders on `sys.path`), starts Python
   and calls `convert_startup.install()`.
3. `convert_startup.py: install()` (in PeelConvert's repo) builds
   `convert_controller.Controller(win.convertPanel())` and keeps it in a module
   global so its signal connections live as long as the app, then
   `convert.update_ui.install_update_service(window, help_menu, is_busy)`.
4. `PeelConvert --python-check` calls `convert_startup.check()`, which imports
   every PySide6 module, loads the conversions, and fails if any shipped
   definition is invalid. `build.py package` runs this check on the installed app.

Where this code is loaded from:

- **Dev build** (`build.py run`): the repository folder itself is on `sys.path`
  (`PEEL_APP_PYTHON_DIR`). Edit a `.py` file and restart the app: no rebuild needed.
- **Staged / installed** (`build.py stage`, `run --staged`, the installer): this repository is
  copied to `<app>/scripts/`. Re-run `stage` after Python changes.
- The **Reload** button re-reads conversion definitions (JSON and `.py` files in the
  conversion folders) but does **not** reload the `convert` package modules. Changes to
  `ops.py`, `run.py`, `tools.py` etc. need an app restart.

### 1.2 The two built-in Python modules

| Module | Generated from | What Python uses |
|---|---|---|
| `PeelCore` (`from PeelCore import work`) | `core/bindings/peelcore.{h,xml}` via `peel_add_core_python()` | `work.Op` (subclass it), `work.Params`, `work.OpState`, `work.LogStream`, `work.Pipeline`, `work.OpRegistry` |
| `convertapp` | `src/bindings.h` + `src/bindings.xml` via `peel_add_python_bindings()` | `convertapp.mainWindow()`, `MainWindow.convertPanel()`, every public method and signal of `ConvertPanel` |

Both are compiled into the exe. Neither can be imported by a plain `python`
outside the app, which is why the tests use a fake PeelCore (§7).

### 1.3 The host API (`_peelhost`, `manifest.json` `host_api`)

What this repo may ask of the app is the **host API**. Its level is in
`manifest.json` (`host_api` {min, max}); an app only loads a downloaded copy
whose range contains the app's level. Level 3 is:

- `PeelCore` (`work.Op`, `Params`, `Pipeline`, `StepExecutor` with
  `setLimit(type, n)` / `limit(type)`, ...), and
- `_peelhost`: `host_api()`, `app_name()`, `user_data_dir()`, `can_verify()`,
  `verify(data, signature)`, `source()`, `exe_path()`, `bundled_dir()`.

Only `convert/host.py` (and the updater glue in `update_ui.py`) touch `_peelhost`.
An app's own module (`convertapp`) is not part of the host API: code here must not
import it. Needing something new from the app means a new level, a new installer,
and the fake in `tests/fakecore/` extended to match. Level 1 (PeelConvert before
2026-11) had no `app_name()` / `user_data_dir()` and expected `convert_startup.py`
in this repo. Level 2 had no `Executor.setLimit()`: `runner.py` limited
conversions itself.

---

## 2. The Python package, file by file

All paths are relative to this repository's root.

| File | Role | Imports PeelCore? |
|---|---|---|
| `convert/__init__.py` | Re-exports `Conversion`, `Job`, `register`, `registry`, `user_dir`. Only imports `conversion`, so conversion files can `from convert import ...` without PeelCore. | no |
| `convert/conversion.py` | `Conversion` base class, `Job`, the `ConversionRegistry` (JSON and `.py` loading), folder locations. | no |
| `convert/conversions/*.json` | Shipped conversion definitions (`ffmpeg.json` today). Any `.py` here is loaded too. | — |
| `convert/conversions/timecode_ops.py` | Burn In Timecode and Export WAV (Broadcast WAV): `runs_itself` conversions that keep the video's timecode, using `values` from the app or ffprobe. | no |
| `convert/timecode.py` | SMPTE timecode text ↔ frames at an exact rate (drop frame included), the Python mirror of core's `TCValue` rules. | no |
| `convert/user_startup.py` | `run(window)`: the user's own start-up code, every `<user data>/userPython/startup/*.py` in name order, each `install(window)` called; failures reported and skipped. An app calls it once its window is up. | no |
| `convert/paths.py` | Output-directory rules and the temp-file name. Pure functions, testable with `ntpath`/`posixpath`. | no |
| `convert/tools.py` + `tools.json` | Find a tool's executable; download, verify (SHA-256) and unpack it. | no |
| `convert/host.py` | What the running app says: `app_name()`, `user_data_dir()`, `api()`. The only place that asks `_peelhost`. | no |
| `convert/run.py` | `run_conversion(...)`: one conversion on one file with log/progress/status callbacks and a cancel event; temp file, rename, cleanup. Runs anywhere (an Op, a worker process, a script). | no |
| `convert/ops.py` | `ConvertOp` and `InstallToolOp`, the `work.Op` subclasses; `ConvertOp` runs `run_conversion()` on a worker thread. | yes |
| `convert/check.py`, `__main__.py` | `python -m convert.check [--app NAME] [folder ...]`: load and validate definitions, exit 1 on problems. | no |
| `convert/mcp_server.py` | MCP protocol (JSON-RPC), HTTP on 127.0.0.1 and stdio. Standard library only. | no |
| `convert/mcp_tools.py` | The tools an AI agent can call (guide, list, validate, test, save, delete) and the limits on them. | no |
| `convert/trial.py` | Generates a sample file and runs a conversion on it in a temp folder (used by `test_conversion`). | no |
| `convert/agent_guide.py` | The text an agent reads: server instructions and the authoring guide. | no |
| `convert/agent_service.py` | On/off setting, port and secret link (`agent.json`), and the per-app connect snippets. | no |
| `convert/agent_loop.py` | "Describe a conversion" agent loop (no Qt): `Session.send`, events, 12-round cap, only read/test tools + `propose_conversion`. | no |
| `convert/agent_model.py` | Model clients: `AnthropicModel` (own key, Messages API) and `CloudModel` (PeelConvert's AI service); urllib, prompt caching, retries, friendly errors. | no |
| `convert/describe_settings.py` | Which AI to use (`source`: PeelConvert's service or own key), the person's API key (DPAPI-encrypted `describe.key`) and model name (`describe.json`). | no |
| `convert/describe_ui.py` | The describe window: AI settings (service or own key), request box, progress, allowance, review card with Add/Discard. | no |
| `convert/cloud_auth.py` | Reads the license file (DPAPI) and signs requests with the machine secret. The only file that touches the secret. | no |
| `convert/cloud_client.py` | Cloud API client: sign in, short-lived token cache, `me`, `status`, friendly errors. | no |
| `convert/agent_ui.py` | The "Connect an AI agent" window, the AI menu, the Connect AI button, the folder watcher. | no (PySide6) |
| `tests/test_*.py`, `tests/fakecore/` | Unit tests, with Python fakes of `PeelCore.work` and `_peelhost` (app name `TestApp`). | fake |
Keep that import boundary: **`conversion`, `paths`, `tools`, `host`, `run` must
never import PeelCore, Qt or an app's module (`convertapp`), and nothing here may
name an app.** That is what lets `convert.check` and most
tests run with a plain Python.

### 2.1 Conversions (`conversion.py`)

A **conversion** is one entry in the combo box: "turn files of these types into
this type, by running this tool with these arguments".

```python
class Conversion:
    id = ""            # unique, stable, e.g. "video.to-mp4". Stored in each Op's "conversion" property.
    label = ""         # shown in the operation combo box; sorted by label within a group
    group = ""         # REQUIRED, never empty: "Video", "Audio", "Image"... fills the group combo box
    tool = "ffmpeg"    # a tool name: key in tools.json / settings.json, or an exe on PATH
    inputs = ()        # accepted extensions without the dot; empty or "*" = anything
    output_ext = ""    # extension of the file written
    output = ""        # name of the file written: {stem}, {name}, {ext}; "" = "{stem}.<output_ext>"
    version = 1        # bump when what it writes changes: an app's past runs then count as out of date
    command = ()       # tool arguments with {input} and {output} placeholders
    args = None        # reserved for user-settable arguments; ignored today

    def accepts(self, path) -> bool          # extension check, case-insensitive
    def output_name(self, input_path) -> str  # the `output` template filled in
    def build_command(self, job) -> list[str] # arguments only, NOT the executable
    def describe(self) -> dict                # plain values for an app (below)
    def problems(self) -> list[str]           # why this definition is invalid; [] if fine
```

**Which files and what name are data.** An app such as PeelPost asks about every
file of a day's scan, so it reads `registry.describe()` once (the same thing
`python -m convert.check --json` prints) and matches extensions itself instead of
calling Python per file. Each entry: `id, label, group, tool, version, inputs`
(lower case, no dot, sorted), `output` (the template), and `python_accepts` /
`python_output`, true when `accepts()` / `output_name()` is overridden and the
data alone doesn't answer. Prefer `inputs` and `output` to overriding: every
shipped conversion is pure data here (a test checks it). `output` is a file
name, not a path: the app chooses the folder. `{stem}` is the name without its
last extension (`a.tar.gz` → `a.tar`), `{name}` the whole name, `{ext}` the
extension without the dot as written.

**Values the app knows.** `values` (a tuple of names from `conversion.VALUES`:
`tc_start`, `tc_rate`, `video_rate`) lists facts about the file the conversion
uses and the app may already have, so it needn't probe again (PeelPost's day
scan reads every video's timecode). `describe()` lists them; the app passes what
it has to `run_conversion(..., values=)`, which gives the conversion only the
names it declares, and none that are empty, in `job.values`. A conversion must
run without them: it finds what's missing itself (the timecode operations call
`timecode_ops.file_values()`, which uses ffprobe). An app that keeps runs puts
the values it passed in its request, so a run counts as stale when they change.
A `run()` puts what the app should keep about the run (the timecode it used,
warnings) in `job.details`; `run_conversion(..., details={})` hands that dict in.
Adding a name to `VALUES` is a host API change (§1.3).

`Job` is what `build_command` receives:

```python
@dataclass
class Job:
    input: str        # full path of the source file
    output: str       # full path of the TEMP file to write (see 2.3), not the final name
    tool_path: str    # full path of the tool's executable
    values: dict      # what the app knows about the file (only declared names)
    details: dict     # run() fills it: what the app keeps about the run
```

`problems()` requires `id`, `label`, a non-blank `group`, `tool`, `output_ext` (or an
`output`), an `output` with `{stem}` or `{name}`, no unknown `{token}` and no folder in
it, a `version` that is a whole number of 1 or more, and — **only if
`build_command` is not overridden** — a non-empty `command` containing both
`{input}` and `{output}`.

**Loading order** (`registry.load_all`): the shipped folder
`convert/conversions/`, then the user folder
`%APPDATA%\<app>\userPython\conversions\`. In each folder, every `*.py` is executed
first (sorted by name), then every `*.json`. A later definition with the same
`id` replaces an earlier one, so a user can override a shipped conversion.

**Errors never stop the app.** A broken file or invalid definition is skipped
and a line is appended to `registry.problems`; the panel shows the first one in
the yellow notice, and `--python-check` / `convert.check` fail on any.

**JSON format.** A file holds one object, a list of objects, or
`{"conversions": [...]}`. Allowed keys are exactly `JSON_FIELDS`:
`id, label, group, tool, inputs, output_ext, output, version, command, args, class`. **Any other key
rejects the entry** (this catches typos). `inputs` and `command` must be lists
of strings, `output` a string. `class` names a `Conversion` subclass, either
`"<stem of a .py in the same folder>.<ClassName>"` or a dotted import path; the
JSON fields are then set on an instance of that class.

**Python format.** A `.py` file in a conversions folder can define and register
a class:

```python
from convert import Conversion, register

@register
class Mp3(Conversion):
    id = "audio.to-mp3"
    label = "Audio to MP3"
    group = "Audio"
    inputs = ("wav", "flac")
    output_ext = "mp3"
    command = ("-i", "{input}", "-q:a", "2", "{output}")
```

The file is imported under the module name `convert_user_<stem>`. It is
re-executed on every Reload, so keep module-level code side-effect free.

### 2.2 Output paths (`paths.py`)

The Output field means:

| Field text | Output folder | Created? |
|---|---|---|
| blank | the source file's folder | — |
| a name without `/` or `\` | that subfolder of the source file's folder | silently, at Start |
| anything with `/` or `\` | that path (relative = relative to the source folder) | after a Yes/No question, at Start |

`output_path(conversion, source, out_text)` returns `(OutputDir, full_path)`
using `conversion.output_name()`. `check_output()` rejects an output equal to
its input (case-insensitive on Windows) or one that already exists. Two queued
files with the same output: the later becomes INVALID ("same output as ...") —
the Controller's `mark_conflicts()` does that through the `conflict` property.

### 2.3 Running a conversion (`ops.py: ConvertOp`)

Properties (all strings, set by the Controller):

| Property | Meaning |
|---|---|
| `conversion` | id of a registered Conversion |
| `input` | full path of the source |
| `output` | full path of the final file; empty until resolved |
| `conflict` | non-empty when another queued Op writes the same output |

Life of one ConvertOp:

1. **Created** in `Controller.add_files`, properties set, `pipeline.addOp(op)`.
   The Pipeline calls `validate()`; the Op is READY or INVALID.
2. **`validate()`** returns a list of human-readable problems (shown in the
   table's Error column): unknown conversion, missing input, extension not
   accepted, tool not found, output problems, conflict, no output yet.
   It is called again whenever a property changes, on Reload, and when the queue
   goes idle (a tool may have just been installed).
3. **`start(inputs, upstream)`** runs on the **Qt main thread with the GIL held**.
   It must return at once: it starts a daemon thread.
4. **Worker thread (`_run`)**: calls
   `run.run_conversion(conversion, input, output, tool_path, log=, progress=, status=,
   cancel=, on_process=)` with the Op's own methods as the callbacks. It writes
   `paths.temp_name(output)` (`a.mp4` → `a.converting.mp4`, keeping the extension so
   the tool picks the right format) and:
   - argv = `[tool_path, "-nostdin", "-hide_banner", "-nostats", "-progress", "pipe:1", "-y"] + conversion.build_command(job)`
   - `subprocess.Popen` with `CREATE_NO_WINDOW`, stdin = DEVNULL.
   - stderr is read on a second thread: every line goes to the Op's stderr log,
     the last 12 are kept for the error message, and ffmpeg's `Duration:` line
     gives the total length (progress lines that come before it are replayed).
   - stdout is parsed as ffmpeg `-progress` output (`out_time_us=...`) to call
     `progress()` and `status("Converting: N%")`. **stdout lines are not logged.**
5. **The outcome**: cancelled → temp file deleted, `run.Cancelled` raised, the Op
   calls `acknowledgeCancel()`; non-zero exit → temp file deleted,
   `ConversionError("ffmpeg exited with code N: <last stderr lines>")`, the Op fails
   with it; final output appeared meanwhile → `ConversionError("output exists")`;
   otherwise `os.replace(temp, output)`, the path is returned and the Op calls
   `complete(Params{output: path})`.
6. Any exception in the worker → temp file removed, `fail(...)` (or
   `acknowledgeCancel()` if cancel was requested). **An Op must never be left RUNNING.**
7. **`onCancel()`** (called from the Cancel/Remove/Clear buttons) sets the cancel
   event and terminates the process if there is one.

### 2.4 Tools (`tools.py`, `tools.json`)

`tools.find(name)` returns the executable path or `None`, trying in order:

0. `PEEL_TOOL_<NAME>` in the environment (upper case, `-` as `_`): the app's own
   copy, when it ships or finds its tools itself (PeelPost sets `PEEL_TOOL_FFMPEG`
   and `PEEL_TOOL_FFPROBE` for its workers). Ignored if the file isn't there.
1. `%APPDATA%\<app>\settings.json` → `{"tools": {"<name>": "C:/path/to/exe"}}`
2. `%APPDATA%\<app>\tools\<name>\**\<exe>` (where downloads are unpacked)
3. `PATH` (`shutil.which`)

`<exe>` is the entry's `"exe"` (default: the tool name), with `.exe` tried first on Windows.

`tools.json` (shipped copy next to `tools.py`, merged with
`%APPDATA%\<app>\tools.json`, user entries win per name):

```json
{
  "tools": {
    "<name>": {
      "exe": "<executable name without .exe>",
      "download": {
        "windows-x86_64": {
          "url": "https://.../archive.zip",
          "sha256": "<64 hex>"            // OR
          "sha256_url": "https://.../checksums.sha256",
          "sha256_name": "<file name in that list, default: last part of url>",
          "path": "*/bin/<exe>.exe",      // glob of the exe inside the zip
          "note": "free text: licence, why this build"
        }
      }
    }
  }
}
```

Rules enforced by `install_problems()` / `install()`:

- Platform keys come from `platform_key()`: `windows-x86_64`, `windows-arm64`,
  `linux-x86_64`, `macos-arm64`, ...
- **A download without `sha256` or `sha256_url` is refused.** Never add one.
- Only **`.zip`** archives are supported. Members that escape the target folder
  are refused. The archive is unpacked into a temp folder and moved into
  `tools/<name>` only after the checksum and the `path` glob both succeed.
- A tool with no usable download is still usable from PATH or settings.json;
  the notice then tells the user to install it themselves instead of showing
  the Install button.

The Controller is generic over tool names: on start-up and on the Install
button it queues an `InstallToolOp` for every tool that some registered
conversion uses, that `find()` cannot locate, and that has a valid download.

### 2.5 Concurrency (`ops.apply_limits`)

Every ConvertOp is independent (no Pipeline edges). How many run at once is the
queue's job: the app calls `ops.apply_limits(executor)` once, which sets core's
per-type limit (`StepExecutor.setLimit(type, n)`, host API 3) from `ops.LIMITS`:
one `convert.job` at a time (ffmpeg uses every core), tool downloads unlimited.
An Op waiting for its turn stays READY (the queue shows it waiting) and cancels
at once. The limit is per Op type, shared by **all** conversions regardless of
tool. Do not serialise Ops with edges instead: one failure would mark every later
Op Dead.

---

## 3. The C++ ↔ Python interface

Everything public on `ConvertPanel` (`src/convertpanel.h`) is callable from Python:

| Python call | Effect |
|---|---|
| `panel.pipeline()` | the `work.Pipeline` (C++-owned; never store Ops elsewhere as the source of truth) |
| `panel.outputDir()` / `setOutputDir(text)` | the Output field |
| `panel.setConversions(ids, labels, groups)` | fill the group and operation combo boxes (same-length lists; groups must be non-empty; the id comes back in `filesAdded`) |
| `panel.setNotice(text, installButton=False)` | yellow banner; empty text hides it |
| `panel.confirm(title, text)` | modal Yes/No, returns bool |
| `panel.run()` | unpause the executor; it pauses itself and emits `queueIdle` when nothing is left |
| `panel.cancelAll()`, `panel.running()` | |

Signals: `filesAdded(QStringList, QString)`, `startClicked(QString)`,
`outputDirChanged(QString)`, `reloadRequested()`, `installToolRequested()`,
`queueIdle()`.

The table, the per-row log and the Op info window (double-click) are generic:
they show any Op's name, type name, state, progress, status, validation problems,
properties, outputs and logs. **A new Op type or a new conversion needs no C++
change to be displayed.**

Op API used from Python (from `PeelCore.work.Op`):

| Method | Thread | Notes |
|---|---|---|
| `typeName()` | override | stable string, used to rebuild saved queues |
| `validate()` | override | list of problem strings; `[]` = READY |
| `start(inputs, upstream)` | override; main thread, GIL held | return quickly |
| `onCancel()` | override | stop the work; then call `acknowledgeCancel()` from the worker |
| `properties().value(name, default)` | any | |
| `setProperty(name, value)` | main thread | rejected while RUNNING; triggers revalidation |
| `revalidate()` | main thread | re-run `validate()` on a READY/INVALID Op |
| `complete(params)`, `fail(msg)`, `acknowledgeCancel()` | any | exactly one of these ends a run; if cancel was requested, cancel wins |
| `setProgress(0.0–1.0)`, `setStatus(text)` | any | runtime only, drives the progress bar |
| `log(work.LogStream.Stdout/Stderr, text)` | any | per-Op log, shown under the table |

Values in `Params` are bool, int, float or str only. Pass paths, not data.

### 3.1 When you need a C++ change

Only when Python needs a new UI capability (a new widget, signal or method):

1. Add the public method or signal to `ConvertPanel` (or `MainWindow`) in
   `src/convertpanel.{h,cpp}`. Use Qt value types (`QString`, `QStringList`, `bool`, `int`).
2. If it returns a pointer Python must not own, add a `<modify-function>` with
   `<define-ownership owner="c++"/>` in `src/bindings.xml` (see `pipeline()`).
3. A **new class** exposed to Python needs: an `<object-type>` in
   `src/bindings.xml`, its header included from `src/bindings.h`, its name in
   `CLASSES` and its header in `DEPENDS` of `peel_add_python_bindings` in
   `CMakeLists.txt`, and its sources in `peel_add_app(... SOURCES ...)`.
4. `python build.py build` regenerates the bindings. Then use it from
   PeelConvert's `app_python/convert_controller.py`.
5. Keep conversion knowledge out of C++. The panel stays generic.

---

## 4. Recipe A — a new conversion that uses ffmpeg

Usually JSON only, no code.

1. Pick the file: add to `convert/conversions/ffmpeg.json` to ship it, or
   create a new `*.json` in that folder for a separate group. (Users put theirs in
   `%APPDATA%\<app>\userPython\conversions\`.)
2. Add an entry:
   ```json
   {
     "id": "video.to-mov-prores",
     "label": "Video to MOV (ProRes 422)",
     "tool": "ffmpeg",
     "inputs": ["mov", "mkv", "mp4"],
     "output_ext": "mov",
     "command": ["-i", "{input}", "-c:v", "prores_ks", "-profile:v", "2", "-c:a", "pcm_s16le", "{output}"]
   }
   ```
   - `id`: `<category>.<verb-or-target>`, lowercase, stable forever (saved in Op properties).
   - Do **not** add `-y`, `-nostdin`, `-hide_banner`, `-nostats` or `-progress`:
     `ConvertOp` adds them.
   - `{output}` is the temp file (`name.converting.mov`); ffmpeg infers the
     container from its extension, so `output_ext` must be a real extension. If the
     extension is ambiguous, add `-f <format>` before `{output}`.
   - Put `{input}` and `{output}` as whole arguments. Never build a shell string:
     there is no shell, each list item is one argv entry, so spaces in paths are safe.
   - Same-format conversions (e.g. `mp4` → `mp4`) are allowed; the path rules
     reject the case where the output would overwrite the input.
3. Check the codec exists in the **shipped ffmpeg build**: `tools.json` downloads the
   BtbN **LGPL** build, which has **no libx264/libx265** (and no other GPL
   libraries). A conversion relying on them works only with a user-supplied ffmpeg.
   Prefer LGPL-available encoders, or document the requirement in the label.
4. Validate: from the repository root, `python -m convert.check` (lists every conversion,
   exit 1 on any problem).
5. Run the tests (§7); `test_shipped_definitions_are_valid` covers shipped JSON.
6. Try it in the app: Reload, add a file, Start. Double-click the row to see the
   exact command line (first stdout log line, `run: ...`) and ffmpeg's stderr.

### 4.1 When JSON is not enough

Use a Python class when the arguments depend on the input (probing, choosing a
filter by extension, multiple inputs derived from the source, etc.):

```python
# convert/conversions/thumbnails.py
import os
from convert import Conversion

class Thumbnail(Conversion):
    def build_command(self, job):
        seek = "00:00:01" if os.path.getsize(job.input) > 1_000_000 else "0"
        return ["-ss", seek, "-i", job.input, "-frames:v", "1", "-q:v", "2", job.output]

    def accepts(self, path):                       # optional: anything beyond extensions
        return super().accepts(path) and os.path.getsize(path) > 0
```
```json
{ "id": "video.thumbnail", "label": "Video thumbnail (JPG)", "inputs": ["mp4", "mov"],
  "output_ext": "jpg", "class": "thumbnails.Thumbnail" }
```

Or register the class directly with `@register` and skip the JSON. Rules:

- `build_command` returns arguments only (not the exe) and must write to `job.output`.
- It runs on the worker thread: it may do slow I/O, but must not touch Qt.
- It must not raise for a valid input; an exception fails the Op with its message.
- Overriding `build_command` disables the `command`/`{input}`/`{output}` check, so test it.
- Need a new JSON key? Add it to `JSON_FIELDS`, give `Conversion` a default
  attribute, extend `_from_json` validation if it is not a plain value, and add
  tests. Unknown keys are otherwise rejected on purpose.

---

## 5. Recipe B — a conversion that uses a different tool

**Important:** today `ConvertOp` is ffmpeg-specific in several places. A
conversion with `"tool": "magick"` would load and validate, but would run
`magick -nostdin -hide_banner -nostats -progress pipe:1 -y ...` and fail. The
first non-ffmpeg tool therefore needs a small refactor of `ops.py` before its
definitions will work.

### 5.1 What is ffmpeg-specific today

| Where (`convert/run.py`) | ffmpeg assumption |
|---|---|
| `_run_tool`: argv prefix | `-nostdin -hide_banner -nostats -progress pipe:1 -y` |
| `_run_tool`: stdout loop → `_Progress` | stdout is `key=value` progress; other lines are dropped, not logged |
| `read_stderr` / `_DURATION` | total length comes from a `Duration:` line on stderr |
| `run_conversion` | error text says "<tool> exited with code N" |
| `paths.temp_name` docstring | "where ffmpeg writes" (behaviour is generic) |

Everything else is already tool-agnostic: `Conversion.tool`, `tools.find`,
`tools.json`, `InstallToolOp`, the Controller's missing-tool notice and Install
button, validation ("<tool> is not installed"), the per-type limit (`ops.LIMITS`).

### 5.2 Refactor to make (once)

Move the tool-specific parts behind `Conversion` hooks, with defaults that
reproduce today's ffmpeg behaviour exactly, so `ffmpeg.json` keeps working
unchanged:

1. In `conversion.py`, add to `Conversion`:
   - `def base_args(self, job) -> list[str]` — arguments put before
     `build_command(job)`. Default: the current ffmpeg prefix when
     `self.tool == "ffmpeg"`, otherwise `[]`.
   - `def parse_stdout(self, line, state) -> float | None` and
     `def parse_stderr(self, line, state) -> float | None` — return a progress
     fraction 0..1 when the line reveals one, else `None`. `state` is a dict the
     Op keeps per run. Default for ffmpeg: today's `_DURATION` and `out_time_us`
     logic; default for other tools: `None`.
   - Optionally `def success(self, code, job) -> bool` (default `code == 0`) for
     tools that return non-zero on warnings, and `def temp_output(self, output)`
     (default `paths.temp_name(output)`) for tools that insist on their own
     output names.
   - Keep these out of `JSON_FIELDS` unless a JSON form is needed; a tool with
     special parsing gets a Python subclass (`"class": ...`).
2. In `run.py`, make `_run_tool` call `conversion.base_args(job)`, feed each stdout
   and stderr line to the matching `parse_*` hook, call `setProgress`/`setStatus`
   when it returns a value, and **log non-progress stdout lines** to the stdout log.
3. Run the existing tests unchanged — they cover the ffmpeg path (progress,
   status, temp-file rename, failure cleanup, cancel). Add tests for a second fake
   tool (see §7) with no progress output and with its own progress format.
4. Update PeelConvert's `convert_startup.report()` (app repo) if it should list every tool, not just ffmpeg.

### 5.3 Then, for each new tool

1. **Make it findable.** Add an entry to `convert/tools.json` with `exe`
   and, if it can be downloaded, a per-platform `download` with `url`, a
   `sha256` or `sha256_url`, and the `path` glob of the exe inside the zip.
   Record licence and source in `note`. Pin a versioned URL with a fixed
   `sha256` when the publisher offers one; use `sha256_url` only for rolling
   releases that publish a checksum list. If the publisher only ships `.7z`,
   `.tar.xz` or an installer, `install()` must be extended first (keep the
   checksum-before-unpack and safe-path rules), or ship no download and let the
   user set the path in settings.json.
2. **Write the conversions** with `"tool": "<name>"`, in a new
   `convert/conversions/<name>.json` (one file per tool keeps things tidy).
   `command` holds the tool's own arguments with `{input}` and `{output}`.
   The tool must:
   - read the input path and write exactly the path in `{output}` (the temp
     file, which keeps the final extension);
   - not prompt (stdin is closed) and not open a window;
   - exit 0 on success and non-zero on failure (or override `success`).
3. **Progress**: if the tool prints progress, subclass `Conversion`, override
   `parse_stdout`/`parse_stderr`, and point the JSON `class` at it. Without
   progress the bar stays empty and the status reads "Converting" until done.
4. **Concurrency**: if the tool is single-threaded, more at once may help, but the
   limit is per Op type (`ops.LIMITS`), not per tool; a per-tool limit needs its
   own Op type or a core change.
5. Check: `python -m convert.check`, the unit tests, then the app with the tool
   (a) on PATH, (b) set in settings.json, (c) missing — the notice should say so
   and offer Install only if a download is defined.

Example (after the refactor):

```json
{
  "id": "image.to-webp-magick",
  "label": "Image to WebP (ImageMagick)",
  "tool": "magick",
  "inputs": ["png", "jpg", "jpeg", "tif", "tiff", "bmp"],
  "output_ext": "webp",
  "command": ["{input}", "-quality", "85", "{output}"]
}
```

---

## 6. Recipe C — a new kind of Op (not a file conversion)

For work that is not "one input file → one output file with a tool" (e.g. merging
several files, probing media info, cleaning the tools folder), write a new
`work.Op` subclass in `convert/ops.py`, following `InstallToolOp`:

```python
NEW_TYPE = "convert.something"

class SomethingOp(work.Op):
    def __init__(self, *args):            # (name) or (uuid, name) when rebuilt from a save
        super().__init__(*args)
        self._cancel = threading.Event()

    def typeName(self):
        return NEW_TYPE

    def validate(self):                   # cheap, no side effects, called often
        return [] if _prop(self, "input") else ["no input"]

    def start(self, inputs, upstream):    # main thread, GIL held: return at once
        self._cancel.clear()
        threading.Thread(target=self._run, daemon=True).start()

    def onCancel(self):
        self._cancel.set()                # and stop any child process

    def _run(self):
        try:
            ...                           # do the work; check self._cancel often
            if self._cancel.is_set():
                self.acknowledgeCancel()
                return
            out = work.Params()
            out.set("result", "...")
            self.complete(out)
        except Exception as exc:          # never leave the Op RUNNING
            self.log(work.LogStream.Stderr, str(exc))
            self.fail(str(exc))
```

Then:

1. Register it in `register_types()` so a saved queue can rebuild it.
2. Create and queue it from the app's glue, e.g. PeelConvert's
   `app_python/convert_controller.py` (`self.pipeline.addOp(op)`, then
   `self.panel.run()` if it should start immediately). If the Controller filters
   by class (`convert_ops()`, `installing()`), decide whether the new Op belongs
   in those lists.
3. If it depends on another Op's result, add an edge
   (`pipeline.addEdge(upstream.id(), op.id())`); its `start()` receives the
   upstream outputs keyed by upstream UUID in `upstream`.
4. If it needs a new button or signal, see §3.1.
5. If it calls a new `work.Op` method, add that method to the fake in
   `tests/fakecore/PeelCore/work.py` too.

Rules for every Op:

- Exactly one of `complete`, `fail`, `acknowledgeCancel` per run, on every path,
  including exceptions and cancel-before-launch.
- Never block in `start()` or `validate()`; never touch Qt widgets from a worker thread.
- Properties are configuration and are frozen while RUNNING; per-run data goes in outputs and logs.
- Clean up partial output on failure and cancel (write to a temp name, rename on success).

---

## 7. Testing

From the repository root:

```
python -m unittest discover -s tests -v     # unit tests: no build, no real ffmpeg
python -m convert.check                     # validate shipped + user conversion definitions
```

- `tests/fakecore/PeelCore/work.py` is a Python stand-in for the C++ `work`
  module (states, properties, revalidate, launch, complete/fail/cancel,
  progress, status, logs). Keep it in step with the real API you use.
- `OpTests` runs `ConvertOp` end to end against `FAKE_FFMPEG`, a Python script
  written to a temp folder and pointed to by a temp `settings.json` (`APPDATA` is
  redirected per test). Copy that pattern for a new tool: write a fake exe
  script that mimics its argv, output, progress format and exit codes, including
  a failure input and a slow input for cancel tests.
- Pure logic (`paths`, `tools.parse_checksums`, loading) is tested without Ops;
  put new pure helpers in non-PeelCore modules so they stay testable.

In the real app (after `python build.py build` when C++ changed):

```
python build.py run -- --python-check        # embedded Python, PeelCore, every shipped conversion
python build.py run                          # manual: add files, Start, double-click a row for logs
python build.py stage && python build.py run --staged -- --python-check   # what the installer ships
```

---

## 8. Checklist before you finish

- [ ] `python -m unittest discover -s tests -v` passes (from the repository root).
- [ ] `python -m convert.check` prints no `PROBLEM:` lines.
- [ ] New shipped tool downloads have a checksum and a `note` with the licence.
- [ ] Codecs/features used exist in the build the app downloads (LGPL ffmpeg: no x264/x265).
- [ ] No PeelCore/Qt import added to `conversion`, `paths`, `tools`, `run`, `host`.
- [ ] Every new Op path ends in `complete`, `fail` or `acknowledgeCancel`, and removes temp output.
- [ ] C++ touched only for new UI capability; `bindings.xml`/`CMakeLists.txt` updated together.
- [ ] `--python-check` passes on a built app if C++ or startup code changed.
- [ ] Docstrings at the top of changed modules still describe them (they are the reference docs).

---

## 9. AI agents writing personal conversions (MCP)

The app can run a small MCP server so a person's own AI app (Claude Code, Cursor, ...) can write
conversions for them. It is off until the person turns it on in **AI > Connect an AI agent...**
(or the **Connect AI...** button next to Reload), which also shows the text to paste into each AI app.

- **Transport:** Streamable HTTP on `127.0.0.1` only, URL `http://127.0.0.1:<port>/mcp/<secret>`.
  The secret and port live in `%APPDATA%\PeelConvert\agent.json`. Host and Origin are checked, so a web
  page in the person's browser cannot talk to it. Without the app: `python -m convert.mcp_server`
  speaks stdio (same tools).
- **Tools:** `get_authoring_guide`, `list_conversions`, `get_conversion`, `list_tools`,
  `tool_capabilities`, `validate_conversion`, `test_conversion`, `save_conversion`, `delete_conversion`.
- **What an agent may do** is enforced in `mcp_tools.py`, not in the prompt: JSON definitions only (no
  `class`, no `.py`), only tools in `tools.json` that are not `bundled_with` another, no `-y`/`-progress`
  style flags, no absolute or `..` paths in `command`, never replace a built-in id or one the person
  wrote by hand. `test_conversion` runs on a generated sample (or a given file, read only) in a temp
  folder.
- **Where files go:** `%APPDATA%\PeelConvert\userPython\conversions\ai.<id>.json`, one file per
  conversion, on that person's computer only. They are personal: nothing here assumes they are
  committed, pushed or contributed. The app polls the folder every 2 seconds and reloads when it
  changes, so a saved conversion shows up without pressing Reload.
- **Changing the tools or the guide:** edit `mcp_tools.py` / `agent_guide.py`. If a conversion rule
  changes (a new forbidden flag, a new allowed field) change it in `check_definition` and in
  `GUIDE` together, and add a case to `tests/test_mcp.py`.
- **Tests:** `tests/test_mcp.py` uses a fake ffmpeg and needs no app. The Qt window is not unit
  tested; check it by hand (AI menu, turn on, copy a snippet, save a conversion from an agent).


## 10. Describe a conversion (in-app agent)

The person types what they want; `agent_loop.Session` runs a model (`agent_model.CloudModel` or `AnthropicModel`)
with `mcp_tools.AGENT_TOOLS`. That list is the read/test tools plus `propose_conversion`; it has no
save or delete, so only the Add button in `describe_ui.py` writes a file (via `save_conversion`,
which re-checks everything). `propose_conversion` refuses a definition that has not passed
`test_conversion` this session. `input_path` is stripped from tool arguments so the model cannot read
the person's files. The system prompt is `agent_guide.DESCRIBE_RULES`.

- Events from the loop: status, message, question, proposal, error, done. The UI receives them on a
  Qt Signal from the worker thread; never touch widgets from the thread.
- The key is stored with DPAPI (Windows) in `describe.key`; the model name is editable because
  model names change (`describe_settings.DEFAULT_MODEL`).
- `describe-usage.jsonl` records token counts per request, never the text.
- Tests: `tests/test_describe.py` (scripted fake model, local fake HTTP server). Real-model quality
  is measured with `tools/measure_describe.py` and `tools/describe_prompts.txt` (needs a key).
- **Which model:** by default `CloudModel` sends each request to PeelConvert's AI service,
  `POST https://asgi.peeldev.com/v1/describe` (repo `web-gateway`; `PEELCONVERT_AI_URL` overrides),
  signed in with the license's cloud token (section 11). The license needs the `hosted_agent`
  entitlement; the service holds the Anthropic key and a daily allowance per license. Tools still run
  on the person's PC; only the model call goes through the service. With **AI settings...** the person
  can use their own Anthropic key instead (`describe_settings` `source: "own_key"`).
- **Changing `DESCRIBE_RULES` or `AGENT_TOOLS`:** the service only accepts prompts it knows, by
  fingerprint (`agent_model.prompt_fingerprint`). Before releasing such a change run
  `python tools/import_prompt.py /data/git/convert/python` in `web-gateway`, commit and deploy it;
  otherwise the app gets `unknown_prompt` (shown as "update needed").
- To add another provider, write a class with `complete(system, messages, tools, cancel)` returning
  `agent_model.Reply`; the loop does not change.


## 11. Cloud sign-in (phase 2)

`cloud_auth.load_credentials()` decrypts `%LOCALAPPDATA%\PeelConvert\license.dat` (the C++ license store: JSON
`product_slug`, `machine_secret`, `offline_jwt`). The machine id hash comes from the offline JWT's `machine` claim, so
nothing is measured again. `cloud_client.CloudClient.sign_in()` POSTs to `/api/licensing/cloud-token/` with HMAC headers
(same message as machine-checkin, without the NIC list) and gets a 15 minute token; `token()` renews it a minute
before expiry. Tokens stay in memory. The Connect window has a "Cloud account" row that runs a sign-in check on a worker thread.

Server side lives in the `web` project: `licensing/cloud_token.py` (token + JWKS endpoints, `ProductEntitlement` model) and
the new `cloud` module (`/api/cloud/v1/status`, `/me`). Set `PEELCONVERT_CLOUD_URL` to point the app at a dev server.
Tests: `tests/test_cloud.py` (fake server). The real client was also run once against the real Django server.
