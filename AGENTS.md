# AGENTS.md — convert-public: editing and adding ops

This file is for coding agents changing the operations Peel apps offer: adding an op, changing
one, adding a tool other than ffmpeg, or adding a new kind of job. Read it before you touch
`convert/`.

> **Status (2026-11-27).** This page describes the layout and words of the ops restructure
> (`Ops Restructure Plan.md` in the PeelConvert repo). The package layout, the class names and
> host API 4, the job type names `job.op` / `job.install`, the panel's `setOps` /
> `filesAdded(paths, opId)`, schema 1 with args (§2.1–2.2, `engine/args.py`), the arg editor
> and its panel API (§2.2, §3) and the agent (§9: action names, guide, `ops/ai/`, trial on
> `run_job`, no app names) are in place. Still to come: §9 moving to `convert/agent/README.md`
> and the other docs (step 8), and PeelPost following (step 9). Where the code and this page disagree, this page is the
> target.

This repository (`convert-public`) holds the operations that every Peel app offering them loads.
PeelConvert is a thin window over it. Other apps (PeelPost) add its ops to their own menus. It
never knows which app runs it: it asks `convert/host.py`, which asks the app (§1.3). In
PeelConvert's source tree it is mounted at `python/`. In an install it is part of the `scripts/`
folder. PeelConvert's window glue (`convert_startup.py`, `convert_controller.py`) is in
PeelConvert's repo (`app_python/`), not here.

Paths below are relative to this repository's root. Build, packaging and release of the app are
covered in the app repo's `README.md`. The work framework (Job, Pipeline, executor) is described
in its `Work Framework.md` and `core/cpp/work/README.md`. This file covers only the ops that sit
on top of them. Everything about AI agents is in `convert/agent/README.md` (§9 until it moves).

## Words

Each of these words means one thing, in code, docs, UI and the agent guide.

| Word | Means | In code |
|---|---|---|
| **op** | An operation definition: "turn these file types into that, using this tool". "The ffmpeg video to MP4 op." | `convert.Op`; one entry in `ops/**/*.json` or one class in `ops/**/*.py` |
| **ops** | A collection of ops: the shipped ones, the user's, the ones an AI wrote | `convert/ops/`, `userPython/ops/`, `convert.registry` |
| **tool** | The program an op runs: ffmpeg, ffprobe, or a built-in Python library named `py_<library>` (`py_ufbx`) | `engine/tools.py`, `engine/tools.json` |
| **arg** | A setting of an op, named by its `key`. For a command op, one piece of its command line (a flag with or without a value, or a bare value). For a Python op, a keyword argument to its entry point | `"args"` in a definition, `engine/args.py` |
| **job** | Anything in the queue. It has state. An `OpJob` is one op on one file | `work::Job` (C++), `OpJob`, `InstallJob` |
| **job spec** | Everything one run of an op needs: input, output, tool path, values, arg values | `convert.JobSpec` |
| **values** | Facts about the file that the app may already know (start timecode, rates) | `JobSpec.values`, `engine.op.VALUES`, `{values.tc_start}` |
| **group** | The heading an op is listed under ("Video", "Audio", "Info") | `Op.group` |

Never write "conversion" except for what an op does. Never call a queue item an "Op". In the UI
the long form is "operation"; "op" is the short form in code and docs. "Tool" always means a
program, never a call an AI can make (those are **actions**, §9).

## Where your change goes

| You want | Do this |
|---|---|
| An op only for you | Put it in the app's user folder (`<user data>/userPython/ops/`; it survives updates and re-installs) and press **Reload** in the app. |
| An op for everyone | Work in a clone of this repo, add the op and its tests, and open a pull request (see `CONTRIBUTING.md`). The maintainer reviews every PR. |
| A C++ or binding change | Needs the app repository and a new installer. This repo cannot carry it. |

User data folder (`convert.host.user_data_dir()`; `%APPDATA%\<app>\` on Windows, `<app>` being the
app running the ops, e.g. `PeelConvert`):

```
<user data>/
  userPython/ops/          the user's own ops (*.json, *.py), any depth; the tool/group layout is allowed
  userPython/ops/ai/       ops saved by an AI agent
  userPython/startup/      start-up scripts (*.py, each with install(window))
  op_args.json             the user's arg values, per op (§2.2)
  tools.json               the user's tool definitions, merged over the shipped ones
  settings.json            {"tools": {"<name>": "C:/path/tool.exe"}}: a tool you already have
  tools/<name>/            where downloaded tools are unpacked
```

Never edit the installed `scripts/` folder: updates and re-installs replace it. Recipe A (§4) and
the `.py` part of §4.1 work from the user folder. Recipes B (§5) and C (§6), and any C++ change,
need the source repositories.

---

## 1. The big picture

Every Peel app is a Qt/C++ app with an embedded Python. PeelConvert is the example here. The split
is strict:

| Side | Owns | Knows nothing about |
|---|---|---|
| C++ (`src/`) | the window, the queue table, the `work::Pipeline`, the `work::StepExecutor` that runs it, the job info window | ops, tools, ffmpeg, output-path rules, arg types |
| Python (`convert/`) | op definitions, args and the arg editor, tool lookup and download, output-path rules, the job classes that do the work | the app's widgets (it only calls the panel's public methods) |

The C++ panel emits signals ("files were added", "Start was clicked"). A Python `Controller`
listens, creates jobs and adds them to the panel's Pipeline. The executor (driven by the Qt event
loop) calls each job's `start()`. The job runs the tool on a worker thread and reports progress,
logs and its final state back through thread-safe job methods. The table follows the Pipeline on
its own.

```
 ConvertPanel (C++)                      Controller (PeelConvert's app_python/convert_controller.py)
 ───────────────────                     ──────────────────────────────────
 filesAdded(paths, opId) ──────────────► add_files: one OpJob per file, arg values copied in,
                                          pipeline.addJob(job)
 argsRequested(opId) ──────────────────► open convert.ui.args_dialog for that op
 outputDirChanged(text) ───────────────► assign_outputs: recompute "output"
 startClicked(outputDir) ──────────────► start: create folders, panel.run()
 installToolRequested() ───────────────► install_tool: queue an InstallJob
 reloadRequested() ────────────────────► reload: re-scan the ops folders
 queueIdle() ──────────────────────────► queue_idle: revalidate, refresh notice

 work::StepExecutor ── job.start(inputs, upstream) ──► OpJob / InstallJob
                                                       (convert/engine/jobs.py)
 table / log / info window ◄── setProgress, setStatus, log, complete/fail/acknowledgeCancel
```

### 1.1 How Python gets loaded

1. `src/main.cpp` creates `MainWindow` (which contains a `ConvertPanel`) and calls
   `appPythonStart()` in `src/appPython.cpp`.
2. `appPythonStart()` fills a config for core's Python host (`core/cpp/pythonhost/pythonHost.h`):
   the built-in modules, **`PeelCore` first**, then `convertapp` (it uses PeelCore's types). The
   host adds `_peelhost`, picks which copy of this repo to load (bundled, a signed update, a
   developer folder or `--python-dir`, put ahead of the app's own folders on `sys.path`), starts
   Python and calls `convert_startup.install()`.
3. `convert_startup.py: install()` (in PeelConvert's repo) builds
   `convert_controller.Controller(win.convertPanel())` and keeps it in a module global so its
   signal connections live as long as the app, then calls
   `convert.update.ui.install_update_service(window, help_menu, is_busy)`.
4. `PeelConvert --python-check` calls `convert_startup.check()`, which imports every PySide6
   module, loads the ops, and fails if any shipped definition is invalid. `build.py package` runs
   this check on the installed app.

Where this code is loaded from:

- **Dev build** (`build.py run`): the repository folder itself is on `sys.path`
  (`PEEL_APP_PYTHON_DIR`). Edit a `.py` file and restart the app. No rebuild is needed.
- **Staged / installed** (`build.py stage`, `run --staged`, the installer): this repository is
  copied to `<app>/scripts/`. Re-run `stage` after Python changes.
- The **Reload** button re-reads op definitions (JSON and `.py` files in the ops folders). It does
  **not** reload the `convert` package. Changes under `engine/`, `media/` etc. need an app restart.

### 1.2 The two built-in Python modules

| Module | Generated from | What Python uses |
|---|---|---|
| `PeelCore` (`from PeelCore import work`) | `core/bindings/peelcore.{h,xml}` via `peel_add_core_python()` | `work.Job` (subclass it), `work.Params`, `work.JobState`, `work.LogStream`, `work.Pipeline`, `work.JobRegistry` |
| `convertapp` | `src/bindings.h` + `src/bindings.xml` via `peel_add_python_bindings()` | `convertapp.mainWindow()`, `MainWindow.convertPanel()`, every public method and signal of `ConvertPanel` |

Both are compiled into the exe. Neither can be imported by a plain `python` outside the app, which
is why the tests use a fake PeelCore (§7).

### 1.3 The host API (`_peelhost`, `manifest.json` `host_api`)

What this repo may ask of the app is the **host API**. Its level is in `manifest.json` (`host_api`
{min, max}). An app only loads a downloaded copy whose range contains the app's level. Level 4 is:

- `PeelCore` with the job names: `work.Job`, `JobState`, `JobObserver`, `JobRegistry`, `Params`,
  `Pipeline` (`addJob`, `jobProgressChanged`, ...), `StepExecutor` with `setLimit(type, n)` /
  `limit(type)`;
- the panel API of §3: `setOps`, `argsRequested(opId)`, `setArgsAvailable(bool)`, and the other
  methods and signals in their op names;
- `_peelhost`: `host_api()`, `app_name()`, `user_data_dir()`, `can_verify()`,
  `verify(data, signature)`, `source()`, `exe_path()`, `bundled_dir()`.

Only `convert/host.py` touches `_peelhost`. An app's own module (`convertapp`) is not part of the
host API: code here must not import it. Needing something new from the app means a new level, a
new installer, and the fake in `tests/fakecore/` extended to match.

Older levels are not supported and there are no compatibility shims: level 3 used `work.Op` and
the "conversion" names, level 2 had no `Executor.setLimit()`, level 1 had no `app_name()` /
`user_data_dir()`.

---

## 2. The Python package

```
convert/
  __init__.py        public API for op authors: Op, JobSpec, OpError, register, registry
  __main__.py        python -m convert  -> engine.check
  host.py            the only file that talks to _peelhost
  user_startup.py    the user's start-up scripts

  engine/            loading, checking and running ops. Never imports Qt, agent/ or update/
    op.py            Op, JobSpec, OpError, VALUES, TOOL_FLAGS
    args.py          arg types, parsing, validation, rendering, formatting, the per-op value store
    registry.py      OpRegistry: JSON and .py loading (recursive), register()
    folders.py       shipped_dir, user_ops_dir, user_python_dir
    paths.py         output-path rules (pure)
    run.py           run_job(): one JobSpec, callbacks, cancel, optional timeout
    tools.py         find, download, verify tools
    tools.json
    jobs.py          OpJob, InstallJob, apply_limits, job type names. The only PeelCore import
    check.py         validate every definition, exit 1 on problems

  ops/               the shipped ops: one folder per tool, one file per group
    ffmpeg/video.json      to-mp4, to-webm, to-gif
    ffmpeg/video.py        burn-in-timecode
    ffmpeg/audio.json      extract-mp3, to-mp3, to-flac, to-wav
    ffmpeg/audio.py        export-bwf
    ffmpeg/image.json      to-png, to-jpg
    ffprobe/info.py        media.meta
    py_ufbx/info.py        fbx.meta

  media/             facts about files, used by ops
    probe.py         ffprobe -> .meta, and the values (timecode, rates) of a file
    fbx.py           ufbx -> .meta
    timecode.py      SMPTE text <-> frames at an exact rate (drop frame included)
    wav.py           Broadcast WAV chunks, set_time_reference
    ffmpeg.py        encoder pick, filter escaping, font lookup

  ui/                PySide6 only, shared by every app
    args_dialog.py   the arg editor (§2.2)

  agent/             everything AI. May use engine/, never the reverse (§9)
  update/            self-update from signed releases
    release.py       pure logic: manifests, signatures, versions
    service.py       checking and downloading, no Qt
    devfolder.py     a developer folder in place of a release
    ui.py            the Help menu entries and dialogs
```

### 2.0 Import rules

A test (`tests/test_imports.py`) walks every module's AST and fails on any of these:

- Only `engine/jobs.py` imports PeelCore.
- Only `ui/`, `*/ui/` and `*/ui.py` import PySide6.
- `engine/`, `ops/` and `media/` never import `agent/`, `update/` or any `ui`.
- Ops import only from `convert` (the public API) and `convert.media`.
- Nothing names an app or imports an app's module (`convertapp`).

These rules are what let `python -m convert` and most tests run with a plain Python, and let an
app that has no window (a PeelPost worker) run ops.

### 2.1 Ops

An **op** is one entry in the operation combo box. It is declared in a JSON file, in a JSON file
with a Python class for anything JSON cannot say, or by a Python class alone. A file holds one op
or a list of them.

#### The definition, schema 1

```json
{
  "schema": 1,
  "id": "video.to-mp4",
  "label": "Video to MP4 (H.264 + AAC)",
  "group": "Video",
  "kind": "command",
  "tool": "ffmpeg",
  "inputs": ["mov", "mkv", "avi"],
  "output": {"name": "{input.stem}_crf{crf.value}", "extension": "mp4"},
  "version": 1,
  "args": [
    {"key": "autorotate", "type": "bool",   "default": true, "true": "1", "false": "0"},
    {"key": "src",        "flag": "-i",     "type": "text", "default": "{input.fullpath}", "use": "fixed"},
    {"key": "crf",        "type": "int",    "default": 23, "min": 0, "max": 51, "use": "always"},
    {"key": "preset",     "type": "choice", "choices": ["fast", "medium", "slow"], "default": "medium"},
    {"key": "vcodec",     "flag": "-c:v",   "type": "text", "default": "libx264", "use": "always"},
    {"key": "an",         "type": "arg",    "use": "off"},
    {"key": "title",      "flag": "-metadata", "type": "text", "default": "title={input.stem} ({vcodec.value})"},
    {"key": "faststart",  "flag": "-movflags", "type": "text", "default": "+faststart"},
    {"key": "acodec",     "flag": "-c:a",   "type": "text", "default": "aac", "use": "fixed"},
    {"key": "dst",        "flag": "",       "type": "text", "default": "{output.fullpath}", "use": "fixed"}
  ]
}
```

| Field | Meaning |
|---|---|
| `schema` | Format version, `1`. Required. |
| `id` | Unique and stable forever: `<category>.<verb-or-target>`, lower case, tool-free (`video.to-mp4`, not `ffmpeg.video.to-mp4`). Jobs and an app's past runs store it. |
| `label` | Shown in the operation combo box. Sorted by label within a group. |
| `group` | Required, never empty: "Video", "Audio", "Image", "Info". Fills the group combo box. |
| `kind` | `"command"` (default): the engine launches the tool with the command line rendered from `args`, or from a Python `build_command(spec, **args)` when JSON cannot say it. `"python"`: the op's `run(spec, cancel, on_process, **args)` does the work and writes the output. |
| `tool` | A tool name: a key in `tools.json` / `settings.json`, an exe on `PATH`, or a built-in `py_<library>` (§2.5). |
| `inputs` | Accepted extensions, without the dot. Empty or `"*"` means anything. Matched without regard to case. |
| `output` | The output file, as an object. `name` is the file name without its extension: a format string, default `"{input.stem}"`, a name only, never a folder. `extension` is required for an op that writes a file. The folder comes from the app's output-path rules (§2.3). |
| `version` | A whole number, 1 or more, default 1. Bump it for changes the definition cannot show, such as an op's Python code. Everything the definition does show is already in the fingerprint (§2.2). |
| `values` | Names from `VALUES` this op uses (below). |
| `args` | The op's args, in order (below). For a `command` op this is the whole command line: input, options and output are all args. There is no separate `command` field. |
| `class` | Optional: a Python `Op` subclass for anything JSON cannot say. `"<stem of a .py in the same folder>.<ClassName>"` or a dotted import path. The JSON fields are set on an instance of it. |

**Any other key rejects the entry**: this catches typos. A new field means a schema change, here
and in the agent guide.

#### Args

| Field | Meaning |
|---|---|
| `key` | An identifier (letters, digits, `_`, not a Python keyword), unique in the op, and not a reserved name (`input`, `output`, `op`, `values`, `spec`, `cancel`, `on_process`). It is shown in the editor, it names the arg's format object (`{crf.value}`), it is the keyword the value is passed as to a Python entry point, and it is the key the value is stored under. |
| `flag` | What goes on the command line. Default `-<key>`. `""` for a bare value with no flag (ffmpeg's output path). |
| `type` | `arg`: the flag alone, no value. `bool`: the flag and a true/false value. `text`, `int`, `float`: the flag and a value. `choice`: the flag and one of `choices`. |
| `default` | The starting value. Not used by `arg`. Required for `bool`, `int`, `float` and `choice`. For `text` it defaults to `""` and may use format fields (`"{input.fullpath}"`, `"title={input.stem}"`). |
| `use` | Whether the user can switch the arg off and change its value (below). Default `"on"`. |
| `true`, `false` | For `bool`: the text written for each value. Default `"1"` and `"0"`. Set `"true"` / `"false"`, `"yes"` / `"no"`, or whatever the tool wants. |
| `choices` | For `choice`: the allowed values. |
| `min`, `max` | For `int` and `float`: optional limits. |
| `label` | Optional longer text for the editor. |

| `use` | Switched on | Value set by | In the editor |
|---|---|---|---|
| `"on"` (default) | Yes, until the user switches it off | The user | Checkbox, ticked |
| `"off"` | No, until the user switches it on | The user | Checkbox, not ticked |
| `"always"` | Always | The user | Checkbox ticked and greyed out |
| `"fixed"` | Always | The definition | Not shown. Use it for the input, the output and anything else the op needs to work. |

**Rendering.** For each arg in order that is switched on: `arg` gives `[flag]`. Every other type
gives `[flag, value]`, or `[value]` when `flag` is `""`, with a `bool` written as its `true` /
`false` text. An empty `text` value is allowed and is passed as an empty value (`[flag, ""]`). An
arg that is off gives nothing, and its `value` field is the empty string.

The definition is the authority wherever it can be: the order of `args` is the order on the
command line. Input options (`autorotate`) go before the `-i` arg and output options go after it.
There are no slots. Each piece is one argv entry and there is no shell, so spaces in paths are
safe.

The engine puts `TOOL_FLAGS` (`-nostdin -hide_banner -nostats -progress pipe:1 -y`) in front of a
command op's rendered args. Definitions must not repeat them.

#### Format fields

Arg values and `output.name` are filled in with Python `str.format` syntax over a small set of
objects. `{object.field}` reads one field. `{object}` alone is the object's main field. `{{` and
`}}` are literal braces. Fields are one level deep and are looked up in plain data, never with
Python attribute access. Indexing, conversions and deeper paths (`{x[0]}`, `{x!r}`, `{a.b.c}`) are
definition errors, so a definition cannot reach into Python.

| Object | Fields | `{object}` alone |
|---|---|---|
| `input` | `fullpath`, `dir`, `basename` (the whole file name), `stem` (without its last extension: `a.tar.gz` → `a.tar`), `extension` (without the dot, as written) | `fullpath` |
| `output` | The same fields, for the output file. `fullpath` is the path the tool must write: the temp file (§2.4). The other fields describe the final file. | `fullpath` |
| `op` | `id`, `label`, `version` | `id` |
| `values` | `tc_start`, `tc_rate`, `video_rate` (empty when unknown and the op did not probe them) | an error |
| each arg, by its `key` | `value` (formatted; empty when the arg is off), `flag` | `value` |

Objects grow by adding fields in `engine/args.py`, in this table and in the agent guide. A field
is never renamed or reused with another meaning within a schema.

**Order of filling in.** `output.name` first. It may use `input`, `op`, `values`, and any arg
whose value does not use `output`. Then the args, each one after the args it uses. An unknown
object or field is a definition error when `check` can see it (literal text) and a job error
otherwise. An arg that uses itself, a loop between args, and an `output.name` that uses `output`
(directly or through an arg) are definition errors.

#### Python ops

```python
from convert import Op, register

@register
class BurnInTimecode(Op):
    id = "video.burn-in-timecode"
    label = "Burn in timecode"
    group = "Video"
    kind = "python"
    tool = "ffmpeg"
    inputs = ("mov", "mp4", "mxf")
    output = {"name": "{input.stem}_tc", "extension": "mp4"}
    values = ("tc_start", "tc_rate", "video_rate")
    args = [{"key": "size", "type": "int", "default": 48, "min": 8, "max": 400}]

    def run(self, spec, cancel, on_process, size=48, **args):
        ...
```

A Python entry point (`run`, or `build_command` for a `command` op) receives the op's arg values as
keyword arguments: every arg that is switched on, by its key, typed (`int`, `float`, `bool`,
`str`), with its format fields filled in. Args that are off are not passed, so the function's own
default applies. **Every entry point takes `**args`**, so a definition can gain an arg without
breaking its code. For a Python op, `flag` and rendering only matter if the code uses them.

Other methods an `Op` subclass may override: `accepts(path)` (beyond extensions), `output_name(
input_path, settings=None)`, `unavailable()` (a reason the op cannot run on this machine, shown as the job's
problem, e.g. a missing library). Overriding `accepts` or `output_name` works, but `describe()`
then marks the op as needing Python per file (`python_accepts` / `python_output`). Prefer data:
every shipped op is pure data there (a test checks it).

A `.py` file in an ops folder is imported under the module name `convert_user_<path>` and is
re-executed on every Reload, so keep module-level code free of side effects. It imports only from
`convert` and `convert.media` (§2.0). Ops that run themselves and need a file's values find missing
ones with `convert.media.probe.file_values()`.

#### The job spec

`JobSpec` is plain data, with no PeelCore, and is what an op's code receives:

```python
@dataclass
class JobSpec:
    input: str          # full path of the source file
    output: str         # full path of the TEMP file to write (§2.4), not the final name
    tool_path: str      # full path of the tool's executable; "" for a built-in tool
    values: dict        # what the app knows about the file (only names the op declares, none empty)
    args: dict          # key -> value: the args that are switched on, typed, format fields filled in
    arg_list: list      # the rendered command line pieces, every switched-on arg in order
    fields: dict        # the format objects: {"input": {...}, "output": {...}, "op": {...}, "values": {...}}
    details: dict       # run() fills it: what the app keeps about the run (timecode used, warnings)
```

**Values the app knows.** `values` (names from `engine.op.VALUES`: `tc_start`, `tc_rate`,
`video_rate`) lists facts about the file that the op uses and the app may already have, so it
needn't probe again (PeelPost's day scan reads every video's timecode). The app passes what it has.
The op gets only the names it declares, and none that are empty. An op must run without them: it
finds what is missing itself. Adding a name to `VALUES` is a host API change (§1.3).

#### `describe()`

An app such as PeelPost asks about every file of a day's scan, so it reads `registry.describe()`
once (the same thing `python -m convert --json` prints) and matches extensions itself instead of
calling Python per file. Each entry: `id`, `label`, `group`, `kind`, `tool`, `version`, `inputs`
(lower case, no dot, sorted), `output` (`name` and `extension`), `values`, `args` (the arg
definitions, as plain values), and `python_accepts` / `python_output`.

#### Loading and errors

**Loading order** (`registry.load_all`): the shipped folder `convert/ops/`, then the user folder
`<user data>/userPython/ops/` (which includes `ai/`). Each folder is walked recursively. In each
folder every `*.py` is executed first (sorted by path), then every `*.json`. A later definition
with the same `id` replaces an earlier one, so a user can override a shipped op. A file's folder
(`ffmpeg/`, `py_ufbx/`) is only a convention: the `tool` field is what counts.

**Errors never stop the app.** A broken file or an invalid definition is skipped and a line is
added to `registry.problems`. The panel shows the first one in the yellow notice, and
`--python-check` / `python -m convert` fail on any.

#### Checks (`engine/check.py`; `agent/actions.py` applies the same ones to AI-written ops)

- `schema` is 1, `kind` is known, `id` and `label` are set, `group` is not empty, an op that writes
  a file has `output.extension`, `output.name` has no folder in it, `version` is a whole number of
  1 or more.
- Arg keys are identifiers, not Python keywords, unique and not reserved. Types and `use` are known.
  `choice` has `choices` and its default is one of them. `int` / `float` defaults parse and sit
  inside `min` / `max`.
- Every arg of type `bool`, `int`, `float` or `choice` has a default.
- `true` / `false` appear only on `bool`, are strings and differ. `"flag": ""` is not used on an
  `arg` (it would render nothing).
- A `command` op has args or a `build_command`. Python entry points take `**args`.
- Every format string uses only known objects and fields, one level deep, with no indexing or
  conversion, and the filling-in order has no loops.

### 2.2 Arg values

In code, an op's values are **settings**: `{key: {"on": bool, "value": typed}}` for every arg, as
`engine.args.resolve(op, given)` returns them (missing keys take the definition's default and
`use`; `strict=True` raises `ArgError` for a value that doesn't fit). `args.load(op)` /
`args.save(op, settings)` read and write the user's store, `args.job_form(op, settings)` is what
a job's `args` property holds, and `args.fill()` / `run.job_spec()` turn settings into the
`JobSpec`.

- **Per op.** The user's values are stored in `<user data>/op_args.json`, by arg key:
  `{"video.to-mp4": {"crf": {"on": true, "value": 20}, "an": {"on": false}}}`. Anything not stored
  takes the definition's default and is on or off as its `use` says. `fixed` args are never
  stored. `always` args store only their value. A stored value that no longer fits the definition
  (a key that is gone, a choice that was removed, a number out of range) is ignored, and the
  default is used.
- **Copied into the job.** When a job is added, its arg values are copied into the job's `args`
  property (JSON), so the job records exactly what it ran with, in the run store. The output path
  is computed from them.
- **Queued jobs keep theirs.** Changing an op's arg values affects only jobs added afterwards. Jobs
  already in the queue, started or not, keep the values and output paths they were added with.
- **Out of date.** `engine.args.fingerprint(op, values)` hashes the whole definition as canonical
  JSON (every field, `fixed` args and `version` included) and the arg values. A past run is out of
  date when its fingerprint differs from the current one. The apps compare fingerprints. PeelPost
  stores one with each run.

**The arg editor** (`convert/ui/args_dialog.py`, PySide6, built from the op's `describe()` data, so
every app gets it and a new arg type ships with a Python update, not an installer). The panel has a
button next to the op combo box. It emits `argsRequested(opId)`, and the Controller opens the
dialog. The button is disabled (`setArgsAvailable(False)`) when the op has no args the user can
change.

```
 Video to MP4 (H.264 + AAC) - arguments
 ┌───────────────────────────────────────────────────┐
 │ [x]  autorotate [x]                               │   bool: checkbox as the value
 │ [■]  crf        [ 23                         ]    │   always: ticked, greyed out
 │ [x]  preset     [ medium                ▾ ]       │   choice: combo box
 │ [■]  vcodec     [ libx264                    ]    │   always
 │ [ ]  an                                           │   arg, use "off": the checkbox is all there is
 │ [x]  title      [ title={input.stem} ({vco ]      │   text: text field
 │ [x]  faststart  [ +faststart                 ]    │
 │                                                   │
 │ Reset to defaults                   Cancel   OK   │
 └───────────────────────────────────────────────────┘
```

Each row has an enable checkbox, the arg's key (or `label`), and a value editor: a text field for
`text` / `int` / `float`, a combo box for `choice`, a checkbox for `bool`, nothing for `arg`.
`fixed` args have no row. Invalid values (not a number, out of range) are marked, and OK is then
disabled. OK saves to `op_args.json`. Jobs already queued are not changed.

### 2.3 Output paths (`engine/paths.py`)

The Output field means:

| Field text | Output folder | Created? |
|---|---|---|
| blank | the source file's folder | — |
| a name without `/` or `\` | that subfolder of the source file's folder | silently, at Start |
| anything with `/` or `\` | that path (relative = relative to the source folder) | after a Yes/No question, at Start |

`output_path(op, source, out_text, settings)` returns `(OutputDir, full_path)` using the op's
`output.name` (filled in with the job's arg values) and `output.extension`. `check_output()` rejects
an output equal to its input (without regard to case on Windows) or one that already exists. When
two queued jobs have the same output, the later one becomes INVALID ("same output as ..."). The
Controller's `mark_conflicts()` does that through the `conflict` property.

### 2.4 Running a job (`engine/jobs.py: OpJob`, `engine/run.py: run_job`)

`OpJob` properties (strings, set by the Controller):

| Property | Meaning |
|---|---|
| `op` | id of a registered op |
| `input` | full path of the source |
| `output` | full path of the final file. Empty until resolved |
| `args` | the arg values the job was added with, as JSON (§2.2) |
| `conflict` | not empty when another queued job writes the same output |

The life of one OpJob:

1. **Created** in `Controller.add_files`, properties set, `pipeline.addJob(job)`. The Pipeline
   calls `validate()`, and the job is READY or INVALID.
2. **`validate()`** returns a list of problems for people to read (shown in the table's Error
   column): unknown op, missing input, extension not accepted, tool not found, the op's
   `unavailable()`, bad arg values, output problems, conflict, no output yet. It is called again
   whenever a property changes, on Reload, and when the queue goes idle (a tool may have just been
   installed).
3. **`start(inputs, upstream)`** runs on the **Qt main thread with the GIL held**. It must return
   at once: it starts a daemon thread.
4. **Worker thread**: builds the `JobSpec` (`run.job_spec(op, source, output, tool_path,
   settings, values)`, which fills in the args and raises `OpError` for a bad value or format
   field) and calls `run.run_job(op, spec, log=, progress=,
   status=, cancel=, on_process=, timeout=None)` with the job's own methods as the callbacks. The
   tool writes `paths.temp_name(output)` (`a.mp4` → `a.converting.mp4`, keeping the extension so
   the tool picks the right format). For a `command` op:
   - argv = `[tool_path, *TOOL_FLAGS, *spec.arg_list]` (or `build_command(spec, **spec.args)`
     instead of `arg_list`).
   - `subprocess.Popen` with `CREATE_NO_WINDOW`, stdin = DEVNULL.
   - stderr is read on a second thread: every line goes to the job's stderr log, the last 12 are
     kept for the error message, and ffmpeg's `Duration:` line gives the total length.
   - stdout is parsed as ffmpeg `-progress` output (`out_time_us=...`) to call `progress()` and
     `status("Running: N%")`. **stdout lines are not logged.**

   A `python` op's `run(spec, cancel, on_process, **spec.args)` is called instead. It writes
   `spec.output` and passes any process it starts to `on_process` so cancel can stop it.
5. **The outcome**: cancelled → temp file deleted, `run.Cancelled` raised, the job calls
   `acknowledgeCancel()`. Non-zero exit → temp file deleted, `OpError("ffmpeg exited with code N:
   <last stderr lines>")`, the job fails with it. The final output appeared meanwhile →
   `OpError("output exists")`. Otherwise `os.replace(temp, output)`, the path is returned, and the
   job calls `complete(Params{output: path})`.
6. Any exception in the worker → temp file removed, `fail(...)` (or `acknowledgeCancel()` if cancel
   was requested). **A job must never be left RUNNING.**
7. **`onCancel()`** (called from the Cancel/Remove/Clear buttons) sets the cancel event and
   terminates the process if there is one.

`run_job` runs anywhere: in a job, a worker process, a script, the agent's trial run (with a
timeout).

### 2.5 Tools (`engine/tools.py`, `engine/tools.json`)

`tools.find(name)` returns the executable path or `None`, trying in order:

0. `PEEL_TOOL_<NAME>` in the environment (upper case, `-` as `_`): the app's own copy, when it
   ships or finds its tools itself (PeelPost sets `PEEL_TOOL_FFMPEG` and `PEEL_TOOL_FFPROBE` for its
   workers). Ignored if the file isn't there.
1. `<user data>/settings.json` → `{"tools": {"<name>": "C:/path/to/exe"}}`
2. `<user data>/tools/<name>/**/<exe>` (where downloads are unpacked)
3. `PATH` (`shutil.which`)

`<exe>` is the entry's `"exe"` (default: the tool name), with `.exe` tried first on Windows.

`tools.json` (the shipped copy next to `tools.py`, merged with `<user data>/tools.json`; user
entries win per name):

```json
{
  "tools": {
    "<name>": {
      "exe": "<executable name without .exe>",
      "bundled_with": "<another tool whose download provides this one>",
      "builtin": true,
      "download": {
        "windows-x86_64": {
          "url": "https://.../archive.zip",
          "sha256": "<64 hex>",
          "sha256_url": "https://.../checksums.sha256",
          "sha256_name": "<file name in that list, default: last part of url>",
          "path": "*/bin/<exe>.exe",
          "note": "free text: licence, why this build"
        }
      }
    }
  }
}
```

(`sha256` **or** `sha256_url`, not both.)

**Built-in tools.** A tool that is a Python library shipped with the app is named
`py_<library>` (`py_ufbx`), never the bare library name, and is listed with `"builtin": true`. It is
always present, has no path and is never downloaded. Its jobs get `tool_path = ""`, and
`list_tools` reports it as built in. If the library is missing from an older build, the op's
`unavailable()` says so and the job is INVALID rather than failing.

Rules enforced by `install_problems()` / `install()`:

- Platform keys come from `platform_key()`: `windows-x86_64`, `windows-arm64`, `linux-x86_64`,
  `macos-arm64`, ...
- **A download without `sha256` or `sha256_url` is refused.** Never add one.
- Only **`.zip`** archives are supported. Members that escape the target folder are refused. The
  archive is unpacked into a temp folder and moved into `tools/<name>` only after the checksum and
  the `path` glob both succeed.
- A tool with no usable download can still be used from PATH or settings.json. The notice then
  tells the user to install it themselves instead of showing the Install button.

The Controller is generic over tool names: on start-up and on the Install button it queues an
`InstallJob` for every tool that some registered op uses, that `find()` cannot locate, that is not
built in, and that has a valid download.

### 2.6 Concurrency (`engine/jobs.py: apply_limits`)

Every OpJob is independent (no Pipeline edges). How many run at once is the queue's job: the app
calls `jobs.apply_limits(executor)` once, which sets core's per-type limit
(`StepExecutor.setLimit(type, n)`) from `jobs.LIMITS`: one `job.op` at a time (ffmpeg uses every
core), `job.install` unlimited. A job waiting for its turn stays READY (the queue shows it
waiting) and cancels at once. The limit is per job type, shared by **all** ops regardless of tool.
Do not serialise jobs with edges instead: one failure would mark every later job Dead.

Job type names: `"job.op"` (`OpJob`) and `"job.install"` (`InstallJob`).

---

## 3. The C++ ↔ Python interface

Everything public on `ConvertPanel` (`src/convertpanel.h`) can be called from Python:

| Python call | Effect |
|---|---|
| `panel.pipeline()` | the `work.Pipeline` (C++-owned; never store jobs elsewhere as the source of truth) |
| `panel.outputDir()` / `setOutputDir(text)` | the Output field |
| `panel.setOps(ids, labels, groups)` | fill the group and operation combo boxes (lists of the same length; groups must not be empty; the id comes back in `filesAdded` and `argsRequested`) |
| `panel.currentOp()` | the id of the op the combo box shows, `""` when there is none |
| `panel.setArgsAvailable(bool)` | enable or disable the Arguments... button for the selected op (the panel disables it whenever the op changes, until Python answers `opSelected`) |
| `panel.setNotice(text, installButton=False)` | yellow banner; empty text hides it |
| `panel.confirm(title, text)` | modal Yes/No, returns bool |
| `panel.run()` | unpause the executor; it pauses itself and emits `queueIdle` when nothing is left |
| `panel.cancelAll()`, `panel.running()` | |

Signals: `filesAdded(QStringList paths, QString opId)`, `argsRequested(QString opId)`,
`opSelected(QString opId)`, `startClicked(QString)`, `outputDirChanged(QString)`,
`reloadRequested()`, `installToolRequested()`, `queueIdle()`.

The table, the per-row log and the job info window (double-click) are generic: they show any job's
name, type name, state, progress, status, validation problems, properties, outputs and logs. **A
new job type or a new op needs no C++ change to be displayed.** UI text says "Operation".

Job API used from Python (from `PeelCore.work.Job`):

| Method | Thread | Notes |
|---|---|---|
| `typeName()` | override | stable string, used to rebuild saved queues |
| `validate()` | override | list of problem strings; `[]` = READY |
| `start(inputs, upstream)` | override; main thread, GIL held | return quickly |
| `onCancel()` | override | stop the work; then call `acknowledgeCancel()` from the worker |
| `properties().value(name, default)` | any | |
| `setProperty(name, value)` | main thread | rejected while RUNNING; triggers revalidation |
| `revalidate()` | main thread | re-run `validate()` on a READY/INVALID job |
| `complete(params)`, `fail(msg)`, `acknowledgeCancel()` | any | exactly one of these ends a run; if cancel was requested, cancel wins |
| `setProgress(0.0–1.0)`, `setStatus(text)` | any | runtime only, drives the progress bar |
| `log(work.LogStream.Stdout/Stderr, text)` | any | per-job log, shown under the table |

Values in `Params` are bool, int, float or str only. Pass paths, not data.

### 3.1 When you need a C++ change

Only when Python needs a new UI capability (a new widget, signal or method):

1. Add the public method or signal to `ConvertPanel` (or `MainWindow`) in
   `src/convertpanel.{h,cpp}`. Use Qt value types (`QString`, `QStringList`, `bool`, `int`).
2. If it returns a pointer Python must not own, add a `<modify-function>` with
   `<define-ownership owner="c++"/>` in `src/bindings.xml` (see `pipeline()`).
3. A **new class** exposed to Python needs: an `<object-type>` in `src/bindings.xml`, its header
   included from `src/bindings.h`, its name in `CLASSES` and its header in `DEPENDS` of
   `peel_add_python_bindings` in `CMakeLists.txt`, and its sources in `peel_add_app(... SOURCES
   ...)`.
4. `python build.py build` regenerates the bindings. Then use it from PeelConvert's
   `app_python/convert_controller.py`.
5. Keep op knowledge out of C++. The panel stays generic: a new arg type is a Python change
   (`engine/args.py`, `ui/args_dialog.py`), never a C++ one.

---

## 4. Recipe A — a new op that uses ffmpeg

Usually JSON only, no code.

1. Pick the file: add to the right group file under `convert/ops/ffmpeg/` to ship it, or create a
   new `<group>.json` there. (Users put theirs in `<user data>/userPython/ops/`.)
2. Add an entry:
   ```json
   {
     "schema": 1,
     "id": "video.to-mov-prores",
     "label": "Video to MOV (ProRes 422)",
     "group": "Video",
     "tool": "ffmpeg",
     "inputs": ["mov", "mkv", "mp4"],
     "output": {"extension": "mov"},
     "args": [
       {"key": "src",     "flag": "-i",         "type": "text", "default": "{input}", "use": "fixed"},
       {"key": "vcodec",  "flag": "-c:v",       "type": "text", "default": "prores_ks", "use": "fixed"},
       {"key": "profile", "flag": "-profile:v", "type": "choice",
        "choices": ["0", "1", "2", "3"], "default": "2", "label": "ProRes profile (0 proxy … 3 HQ)"},
       {"key": "acodec",  "flag": "-c:a",       "type": "text", "default": "pcm_s16le"},
       {"key": "dst",     "flag": "",           "type": "text", "default": "{output}", "use": "fixed"}
     ]
   }
   ```
   - `id`: `<category>.<verb-or-target>`, lower case, no tool name, stable forever.
   - Do **not** add `-y`, `-nostdin`, `-hide_banner`, `-nostats` or `-progress`: the engine adds
     them.
   - `{output}` is the temp file (`name.converting.mov`). ffmpeg picks the container from its
     extension, so `output.extension` must be a real extension. If the extension is ambiguous, add
     a `fixed` `-f <format>` arg before the output arg.
   - Make the input, the output and anything without which the op is no longer itself `fixed`.
     Expose what a person would reasonably change (quality, preset, a codec choice) as `on` or
     `always`, and things they might add as `off`.
   - Same-format ops (`mp4` → `mp4`) are allowed. The path rules reject an output that would
     overwrite the input.
3. Check the codec exists in the **shipped ffmpeg build**: `tools.json` downloads the BtbN **LGPL**
   build, which has **no libx264/libx265** (and no other GPL libraries). An op relying on them works
   only with a user-supplied ffmpeg. Prefer LGPL-available encoders, or say so in the label.
4. Validate: from the repository root, `python -m convert` (lists every op, exit 1 on any problem).
5. Run the tests (§7). `tests/ops/test_shipped.py` covers shipped definitions.
6. Try it in the app: Reload, add a file, open the arg editor, Start. Double-click the row to see
   the exact command line (the first stdout log line, `run: ...`) and ffmpeg's stderr.

### 4.1 When JSON is not enough

Use a Python class when the command line depends on the input (probing, choosing a filter by
extension, several inputs derived from the source, etc.):

```python
# convert/ops/ffmpeg/thumbnail.py
import os
from convert import Op

class Thumbnail(Op):
    def build_command(self, spec, quality=2, **args):
        seek = "00:00:01" if os.path.getsize(spec.input) > 1_000_000 else "0"
        return ["-ss", seek, "-i", spec.input, "-frames:v", "1", "-q:v", str(quality), spec.output]

    def accepts(self, path):                       # optional: anything beyond extensions
        return super().accepts(path) and os.path.getsize(path) > 0
```
```json
{ "schema": 1, "id": "video.thumbnail", "label": "Video thumbnail (JPG)", "group": "Image",
  "tool": "ffmpeg", "inputs": ["mp4", "mov"], "output": {"extension": "jpg"},
  "args": [{"key": "quality", "type": "int", "default": 2, "min": 1, "max": 31}],
  "class": "thumbnail.Thumbnail" }
```

Or register the class directly with `@register` and skip the JSON. Rules:

- `build_command` returns arguments only (not the exe) and must write to `spec.output`. It takes
  `**args`.
- It runs on the worker thread: it may do slow I/O but must not touch Qt.
- It must not raise for a valid input. An exception fails the job with its message.
- With `build_command`, the args still define the editor and the values, but their rendering is
  ignored unless the code uses `spec.arg_list`. Test it.
- For work that is not "the tool writes the output", use `kind = "python"` and `run()` (see
  `ops/ffprobe/info.py`, which reads ffprobe's output and writes a `.meta` file). Shared helpers
  go in `convert/media/`, not in an op file.
- Need a new definition field? It is a schema change: add it to the field list in
  `engine/op.py`, give `Op` a default, extend parsing and the checks, add it to this page and the
  agent guide, and add tests. Unknown keys are otherwise rejected on purpose.

---

## 5. Recipe B — an op that uses a different tool

**Important:** today `run_job` is ffmpeg-specific in several places. An op with `"tool": "magick"`
would load and validate, but would run `magick -nostdin -hide_banner -nostats -progress pipe:1 -y
...` and fail. The first non-ffmpeg tool therefore needs a small refactor of `engine/run.py`
before its ops will work. (ffprobe is only used by `python` ops, which build their own command
lines.)

### 5.1 What is ffmpeg-specific today

| Where (`convert/engine/run.py`) | ffmpeg assumption |
|---|---|
| argv prefix | `TOOL_FLAGS`: `-nostdin -hide_banner -nostats -progress pipe:1 -y` |
| stdout loop → progress | stdout is `key=value` progress; other lines are dropped, not logged |
| stderr reader | total length comes from a `Duration:` line on stderr |
| error text | "<tool> exited with code N" |

Everything else is already tool-agnostic: `Op.tool`, `tools.find`, `tools.json`, `InstallJob`, the
Controller's missing-tool notice and Install button, validation ("<tool> is not installed"), the
per-type limit.

### 5.2 Refactor to make (once)

Move the tool-specific parts behind `Op` hooks, with defaults that reproduce today's ffmpeg
behaviour exactly, so the shipped ffmpeg ops keep working unchanged:

1. In `engine/op.py`, add to `Op`:
   - `def base_args(self, spec) -> list[str]`: arguments put before the rendered args. Default:
     `TOOL_FLAGS` when `self.tool == "ffmpeg"`, otherwise `[]`.
   - `def parse_stdout(self, line, state) -> float | None` and
     `def parse_stderr(self, line, state) -> float | None`: return a progress fraction 0..1 when
     the line reveals one, else `None`. `state` is a dict kept per run. Default for ffmpeg: today's
     `Duration:` and `out_time_us` logic. Default for other tools: `None`.
   - Optionally `def success(self, code, spec) -> bool` (default `code == 0`) for tools that return
     non-zero on warnings, and `def temp_output(self, output)` (default `paths.temp_name(output)`)
     for tools that insist on their own output names.
   - Keep these out of the definition fields unless a JSON form is needed. A tool with special
     parsing gets a Python subclass (`"class": ...`).
2. In `engine/run.py`, call `op.base_args(spec)`, feed each stdout and stderr line to the matching
   `parse_*` hook, call `setProgress` / `setStatus` when it returns a value, and **log
   non-progress stdout lines** to the stdout log.
3. Run the existing tests unchanged. They cover the ffmpeg path (progress, status, temp-file
   rename, failure cleanup, cancel). Add tests for a second fake tool (§7) with no progress output
   and with its own progress format.
4. Update PeelConvert's `convert_startup.report()` (app repo) if it should list every tool, not
   just ffmpeg.

### 5.3 Then, for each new tool

1. **Make it findable.** Add an entry to `convert/engine/tools.json` with `exe` and, if it can be
   downloaded, a per-platform `download` with `url`, a `sha256` or `sha256_url`, and the `path`
   glob of the exe inside the zip. Record licence and source in `note`. Pin a versioned URL with a
   fixed `sha256` when the publisher offers one. Use `sha256_url` only for rolling releases that
   publish a checksum list. If the publisher only ships `.7z`, `.tar.xz` or an installer,
   `install()` must be extended first (keep the checksum-before-unpack and safe-path rules), or
   ship no download and let the user set the path in settings.json. A Python library is a built-in
   tool instead: `py_<library>`, `"builtin": true` (§2.5).
2. **Write the ops** with `"tool": "<name>"`, in `convert/ops/<name>/<group>.json`. The args hold
   the tool's own command line, with the input and output as `fixed` args. The tool must:
   - read the input path and write exactly the `{output}` path (the temp file, which keeps the
     final extension);
   - not prompt (stdin is closed) and not open a window;
   - exit 0 on success and non-zero on failure (or override `success`).
3. **Progress**: if the tool prints progress, subclass `Op`, override `parse_stdout` /
   `parse_stderr`, and point the JSON `class` at it. Without progress the bar stays empty and the
   status reads "Running" until done.
4. **Concurrency**: if the tool is single-threaded, running more at once may help, but the limit is
   per job type (`jobs.LIMITS`), not per tool. A per-tool limit needs its own job type or a core
   change.
5. Check: `python -m convert`, the unit tests, then the app with the tool (a) on PATH, (b) set in
   settings.json, (c) missing. The notice should say so, and offer Install only if a download is
   defined.

Example (after the refactor), `convert/ops/magick/image.json`:

```json
{
  "schema": 1,
  "id": "image.to-webp",
  "label": "Image to WebP (ImageMagick)",
  "group": "Image",
  "tool": "magick",
  "inputs": ["png", "jpg", "jpeg", "tif", "tiff", "bmp"],
  "output": {"extension": "webp"},
  "args": [
    {"key": "src",     "flag": "",         "type": "text", "default": "{input}", "use": "fixed"},
    {"key": "quality", "flag": "-quality", "type": "int",  "default": 85, "min": 1, "max": 100, "use": "always"},
    {"key": "dst",     "flag": "",         "type": "text", "default": "{output}", "use": "fixed"}
  ]
}
```

Op ids carry no tool name, so two ops that make the same kind of file with different tools need
different ids by what they make (`image.to-webp`, `image.to-webp-lossless`), and a user op with the
same id replaces the shipped one.

---

## 6. Recipe C — a new kind of job (not an op on a file)

For work that is not "one op on one file" (e.g. merging several files, cleaning the tools folder),
write a new `work.Job` subclass in `convert/engine/jobs.py`, following `InstallJob`:

```python
SOMETHING_TYPE = "job.something"

class SomethingJob(work.Job):
    def __init__(self, *args):            # (name) or (uuid, name) when rebuilt from a save
        super().__init__(*args)
        self._cancel = threading.Event()

    def typeName(self):
        return SOMETHING_TYPE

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
        except Exception as exc:          # never leave the job RUNNING
            self.log(work.LogStream.Stderr, str(exc))
            self.fail(str(exc))
```

Then:

1. Register it in `register_types()` so a saved queue can rebuild it, and give it a limit in
   `LIMITS` if it needs one.
2. Create and queue it from the app's glue, e.g. PeelConvert's `app_python/convert_controller.py`
   (`self.pipeline.addJob(job)`, then `self.panel.run()` if it should start at once). If the
   Controller filters by class (`op_jobs()`, `installing()`), decide whether the new job belongs in
   those lists.
3. If it depends on another job's result, add an edge (`pipeline.addEdge(upstream.id(),
   job.id())`). Its `start()` receives the upstream outputs keyed by upstream UUID in `upstream`.
4. If it needs a new button or signal, see §3.1.
5. If it calls a new `work.Job` method, add that method to the fake in
   `tests/fakecore/PeelCore/work.py` too.

Rules for every job:

- Exactly one of `complete`, `fail`, `acknowledgeCancel` per run, on every path, including
  exceptions and cancel-before-launch.
- Never block in `start()` or `validate()`. Never touch Qt widgets from a worker thread.
- Properties are configuration and are frozen while RUNNING. Per-run data goes in outputs and logs.
- Clean up partial output on failure and cancel (write to a temp name, rename on success).

---

## 7. Testing

From the repository root:

```
python -m unittest discover -s tests -t . -v   # unit tests: no build, no real ffmpeg
python -m convert                              # validate shipped + user op definitions
```

Tests mirror the package: `tests/engine/`, `tests/ops/`, `tests/media/`, `tests/agent/`,
`tests/update/`, plus `tests/test_imports.py` (the rules of §2.0).

- `tests/fakecore/PeelCore/work.py` is a Python stand-in for the C++ `work` module (states,
  properties, revalidate, launch, complete/fail/cancel, progress, status, logs), using the job
  names. Keep it in step with the real API you use. `tests/fakecore/_peelhost.py` fakes the host
  (app name `TestApp`, host API 4).
- `tests/engine/test_jobs.py` runs `OpJob` end to end against a fake ffmpeg
  (`tests/fakecore/faketool.py`), pointed to by a temp `settings.json` (the user data folder is
  redirected per test). Copy that pattern for a new tool: a fake exe script that mimics its argv,
  output, progress format and exit codes, including a failing input and a slow input for cancel
  tests.
- `tests/engine/test_args.py` covers parsing, the checks, rendering, `use`, the formatter (every
  object and field, the forbidden forms, the filling-in order and loops), `op_args.json` and the
  fingerprint.
- Pure logic (`paths`, `tools.parse_checksums`, loading, args) is tested without jobs. Put new pure
  helpers in modules that don't import PeelCore so they stay testable.
- `tests/test_real_tools.py` runs the shipped ops against a real ffmpeg when one is found, with
  default and changed arg values. It is skipped otherwise.

In the real app (after `python build.py build` when C++ changed):

```
python build.py run -- --python-check        # embedded Python, PeelCore, every shipped op
python build.py run                          # by hand: add files, edit args, Start, double-click a row for logs
python build.py stage && python build.py run --staged -- --python-check   # what the installer ships
```

---

## 8. Checklist before you finish

- [ ] `python -m unittest discover -s tests -t . -v` passes (from the repository root).
- [ ] `python -m convert` prints no `PROBLEM:` lines.
- [ ] The import rules (§2.0) hold: `tests/test_imports.py` passes.
- [ ] New and changed definitions have `"schema": 1`, tool-free ids, and `fixed` input and output
      args.
- [ ] Python entry points take `**args`.
- [ ] New shipped tool downloads have a checksum and a `note` with the licence.
- [ ] Codecs and features used exist in the build the app downloads (LGPL ffmpeg: no x264/x265).
- [ ] Every new job path ends in `complete`, `fail` or `acknowledgeCancel`, and removes temp output.
- [ ] C++ touched only for new UI capability; `bindings.xml` / `CMakeLists.txt` updated together.
- [ ] `--python-check` passes on a built app if C++ or start-up code changed.
- [ ] The words of the glossary are used (op, ops, tool, arg, job, job spec, values, group).
- [ ] Docstrings at the top of changed modules still describe them (they are the reference docs).

---

## 9. AI agents (moves to `convert/agent/README.md`)

Everything AI lives in `convert/agent/`. It may use `engine/`; `engine/`, `ops/` and `media/`
never import it.

```
agent/
  README.md          this section, expanded
  guide.py           the text an agent reads: instructions(), guide(), describe_rules(); the app's name from convert.host
  actions.py         the calls an AI can make, and the limits on them
  trial.py           sample file + trial run, built on engine.run.run_job with a timeout
  keystore.py        DPAPI / 0600 secret storage, shared by describe and cloud
  mcp/server.py      MCP protocol (JSON-RPC), HTTP on 127.0.0.1 and stdio. Standard library only
  mcp/service.py     on/off, port, secret, the per-app connect snippets
  describe/loop.py   the "Describe an operation" agent loop (no Qt)
  describe/model.py  Anthropic Messages API client
  describe/settings.py  the person's API key and model name
  cloud/auth.py      reads the license file and signs requests with the machine secret
  cloud/client.py    cloud API client
  ui/connect.py      the "Connect an AI agent" window, the AI menu, the folder watcher
  ui/describe.py     the describe window
```

### 9.1 MCP: a person's own AI app writing their ops

The app can run a small MCP server so a person's own AI app (Claude Code, Cursor, ...) can write
ops for them. It is off until the person turns it on in **AI > Connect an AI agent...** (or the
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

### 9.2 Describe an operation (in-app agent, the person's own API key)

The person types what they want. `agent.describe.loop.Session` runs a model
(`agent.describe.model.AnthropicModel`) with `actions.AGENT_ACTIONS`: the read and test actions
plus `propose_op`. It has no save or delete, so only the Add button in `agent/ui/describe.py`
writes a file (through `save_op`, which re-checks everything). `propose_op` refuses a definition
that has not passed `test_op` in this session. `input_path` is removed from action arguments so
the model cannot read the person's files. The system prompt is `guide.describe_rules()`.

- Events from the loop: status, message, question, proposal, error, done. The UI receives them on a
  Qt Signal from the worker thread. Never touch widgets from the thread.
- The key is stored through `agent/keystore.py` in `describe.key`. The model name is editable
  because model names change (`describe.settings.DEFAULT_MODEL`).
- `describe-usage.jsonl` records token counts per request, never the text.
- Tests: `tests/agent/test_describe.py` (scripted fake model, local fake HTTP server). Real-model
  quality is measured with `tools/measure_describe.py` and `tools/describe_prompts.txt` (needs a
  key).
- To add another provider, write a class with `complete(system, messages, tools, cancel)` returning
  `model.Reply`. The loop does not change.

### 9.3 Cloud sign-in

`agent.cloud.auth.load_credentials()` decrypts the C++ license store (`license.dat` in the local
app data folder: JSON `product_slug`, `machine_secret`, `offline_jwt`) through `agent/keystore.py`.
The machine id hash comes from the offline JWT's `machine` claim, so nothing is measured again.
`agent.cloud.client.CloudClient.sign_in()` POSTs to `/api/licensing/cloud-token/` with HMAC
headers (the same message as machine-checkin, without the NIC list) and gets a 15 minute token.
`token()` renews it a minute before it expires. Tokens stay in memory. The Connect window has a
"Cloud account" row that runs a sign-in check on a worker thread.

The server side is in the `web` project: `licensing/cloud_token.py` (token and JWKS endpoints,
`ProductEntitlement` model) and the `cloud` module (`/api/cloud/v1/status`, `/me`). Set
`PEEL_CLOUD_URL` to point the app at a dev server. Tests: `tests/agent/test_cloud.py` (fake
server).
