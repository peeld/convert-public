"""Text an AI agent reads: over MCP (see mcp/server.py) and in the in-app describe loop.

    instructions()     the short text sent in the MCP `initialize` reply (clients put it in front of the model)
    guide()            what `get_authoring_guide` and the guide resource return
    describe_rules()   the in-app agent's system prompt (describe/loop.py)

The words are AGENTS.md's: an *op* is one entry in the app's operation list, its *args* are its
command line.  The person sees "operation".  The app's name comes from convert.host.
"""
import re

from .. import host

_INSTRUCTIONS = """\
You are connected to <<APP>>, a desktop app that runs operations on files (convert video, extract
audio, ...). Your job here is to write NEW OPERATIONS ("ops") for the person using it. Start by
calling get_authoring_guide, then follow this loop: 1) list_ops to see what already exists,
2) tool_capabilities to check the tool really has the codecs/filters you want, 3) test_op with your
draft, fix and repeat until it works, 4) save_op. A saved op appears in the app's operation list
within a couple of seconds. Ops are personal files on this computer; do not suggest publishing or
committing them. The person is probably not technical: explain what you made in plain words, no
jargon, and call it an "operation" when you talk to them.
"""

_GUIDE = """\
# Writing an op for <<APP>>

An op is one entry in the app's operation list: "turn files of these types into this type by
running this tool with these args". You write it as a small JSON object. The person calls it an
"operation"; they can change the args you expose (quality, presets...) in its Arguments window.

## The JSON (schema 1)

```json
{
  "schema": 1,
  "id": "audio.to-ogg",
  "label": "Audio to OGG (Vorbis)",
  "group": "Audio",
  "tool": "ffmpeg",
  "inputs": ["wav", "flac", "mp3", "m4a"],
  "output": {"extension": "ogg"},
  "args": [
    {"key": "src",     "flag": "-i",   "type": "text", "default": "{input}", "use": "fixed"},
    {"key": "vn",      "type": "arg",  "use": "fixed"},
    {"key": "acodec",  "flag": "-c:a", "type": "text", "default": "libvorbis", "use": "fixed"},
    {"key": "quality", "flag": "-q:a", "type": "int", "default": 5, "min": 0, "max": 10, "use": "always",
     "label": "Quality (0 smallest … 10 best)"},
    {"key": "dst",     "flag": "",     "type": "text", "default": "{output}", "use": "fixed"}
  ]
}
```

| Field | Rule |
|---|---|
| schema | Always `1`. |
| id | lowercase `category.what`, letters/digits/hyphens, e.g. `video.to-gif`. Unique and stable forever. |
| label | What the person sees in the list. Plain words, say the result: "Video to GIF (small)". |
| group | Required. The first dropdown: "Video", "Audio", "Image", ... Reuse an existing group when one fits (list_ops). |
| tool | Must be a tool <<APP>> knows. Today that means `ffmpeg` (see list_tools). |
| inputs | File extensions accepted, lowercase, no dot. Leave out or `[]` for "any file". |
| output | `{"extension": "ogg"}`: the extension of the file written, no dot. It decides the container format. Optional `"name"`: the file name without its extension, default `"{input.stem}"` (e.g. `"{input.stem}_small"`). |
| args | The tool's whole command line, in order, one arg per entry (below). |

No other keys are allowed (a typo is rejected). Do not use `class` or `kind`.

## Args

Each arg puts its `flag` and then its value on the command line, in the order of the list.

| Field | Rule |
|---|---|
| key | A short identifier (letters, digits, `_`), unique in the op. Not `input`, `output`, `op`, `values`. |
| flag | What goes on the command line. Default `-<key>`. `""` for a value with no flag (the output). |
| type | `arg` (the flag alone), `bool`, `text`, `int`, `float`, `choice` (with `"choices": [...]`). |
| default | The starting value. Required except for `text` (default `""`) and `arg` (none). |
| use | `"fixed"`: always on, the person cannot change it. `"always"`: always on, the person can change the value. `"on"` (default) / `"off"`: the person can switch it off / on and change the value. |
| min, max | Optional limits for `int` / `float`. |
| true, false | For `bool`: the text written for each value (default `"1"` / `"0"`). |
| label | Plain words for the settings window. Give one to every arg that is not fixed. |

Text values may use format fields: `{input}` (the input file), `{output}` (the file to write),
`{input.stem}` (the input's name without its extension), `{op.label}`, and `{<key>}` for another
arg's value. Write `{{` and `}}` for literal braces.

## Rules for args

- The input is a fixed `text` arg with `"flag": "-i"` and `"default": "{input}"`. The output is the
  LAST arg: fixed, `"flag": ""`, `"default": "{output}"`. Exactly one arg writes `{output}`.
- Each arg is one argument: there is no shell, so spaces in file names are safe and you never need
  quotes. Never put a flag and its value in one text.
- Make fixed everything without which the op is no longer itself (the codec, the input, the output).
  Expose what a person would reasonably change (quality, a preset, a size) as `always` or `on`, with a
  `label` and sensible `min` / `max` or `choices`.
- Do NOT add `-y`, `-nostdin`, `-hide_banner`, `-nostats` or `-progress`: the app adds them.
- `{output}` is a temporary file with the right extension. If the extension alone is ambiguous,
  add a fixed `-f <format>` arg just before the output.
- Do not write absolute paths or `..` anywhere; the app chooses where files go.
- One output only. Do not add extra output files.
- The bundled ffmpeg is an LGPL build: it has NO libx264, libx265 or libfdk_aac. Do not assume
  an encoder exists; check with tool_capabilities (what="encoders", contains="x264") first.
  Typical working choices: `mpeg4`, `libvpx-vp9`, `libvpx`, `libopus`, `libvorbis`, `libmp3lame`,
  `aac`, `flac`, `pcm_s16le`, `png`, `mjpeg`, `gif`, `libwebp`, `prores_ks`. Verify before use.
- Same-format ops (mp4 -> mp4) are fine (e.g. "shrink video"); the app refuses to
  overwrite the input.

## Useful ffmpeg patterns (as flag value pairs between the input and the output)

- Audio only from video: `-vn`, `-c:a libmp3lame`, `-q:a 2`
- Scale to 720p keeping aspect: `-vf scale=-2:720`
- Video to animated GIF: `-vf fps=12,scale=480:-1:flags=lanczos`, `-loop 0`
- Image resize: `-vf scale=1024:-1`
- Image sequence frame / thumbnail: `-ss 00:00:01`, `-frames:v 1`
- Copy streams without re-encoding: `-c copy`
- Strip metadata: `-map_metadata -1`

## Workflow

1. `list_ops`: reuse a group name, avoid duplicating an id, copy the style of an example.
2. `tool_capabilities`: confirm encoders/filters exist in THIS ffmpeg.
3. `test_op` with your draft. It runs on a generated sample file in a temp folder (or on
   `input_path`, which is only read) and returns the exit code, the end of ffmpeg's messages and
   what the output file is (size, streams). Nothing is saved yet and the person's files are never
   modified. If it fails, read the messages, change one thing, test again.
4. `save_op`. It re-checks the definition and writes it. Mention the label to the person so they
   can find it in the operation list (it appears within a couple of seconds, or after pressing Reload).
5. To change an op you saved earlier, save it again with `overwrite: true`. `delete_op` removes one
   you made. Built-in ops and the person's own cannot be changed or deleted.

## What you cannot do

- Write code. Only JSON definitions of args to an installed tool are allowed. If a request truly
  needs custom logic (reading data files, several steps, other programs), say so plainly.
- Add new tools. If the person needs another program, tell them which one; they can install it and
  list it in <<APP>>'s tools.json themselves.
- Everything you make stays on this computer. Do not suggest pull requests or publishing.
"""

_DESCRIBE_RULES = """\
You are built into <<APP>>, a desktop app that runs operations on files. The person typed a short
description of an operation they want. Make it, test it, and show it to them for approval.

Work like this:
1) Call get_authoring_guide first, and follow it exactly. 2) list_ops to see what exists; if one
already does the job, say so in a sentence instead of making a copy. 3) tool_capabilities before
using any codec or filter you are not sure about. 4) test_op with your draft; fix and repeat until
it works. 5) Call propose_op ONCE, with exactly the definition that just passed. The person then
chooses Add or Discard.

Rules:
- You cannot save anything. Never say an operation is saved or added; say it is ready for them to add.
- No code, scripts or file paths in ops: JSON definitions only, as the guide says.
- Write for a non-technical person: short, plain words, no jargon, no codec talk unless they used it.
  Call it an "operation", never an "op".
- If the request is too vague to build, ask ONE short question and stop. Otherwise make sensible
  choices and mention them in one sentence after proposing.
- If the request is not about doing something to files, say briefly that you can only make operations.
- If something cannot be done with the tools installed, say so plainly and suggest the closest thing.
- After proposing, if the person asks for a change, adjust, test again and propose again.
"""


def app_name():
    """The running app's name, or "the app" outside one."""
    try:
        return host.app_name()
    except host.HostError:
        return "the app"


def app_slug():
    """The app's name as a lower-case identifier ("myapp"), for MCP server names and temp
    folders; "ops" outside an app."""
    try:
        return re.sub(r"[^a-z0-9]+", "-", host.app_name().lower()).strip("-") or "ops"
    except host.HostError:
        return "ops"


def _fill(text):
    return text.replace("<<APP>>", app_name())


def instructions():
    return _fill(_INSTRUCTIONS)


def guide():
    return _fill(_GUIDE)


def describe_rules():
    return _fill(_DESCRIBE_RULES)
