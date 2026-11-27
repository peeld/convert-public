"""Op: one operation definition, "turn these file types into that, using this tool".

An op is declared in a JSON file, in a JSON file with a Python class for anything JSON
cannot say, or by a Python class alone (registry.py loads them).  A bad definition is
skipped and reported in `registry.problems`; it never stops the app.  The format is
schema 1 (AGENTS.md section 2.1):

    {
      "schema": 1,
      "id": "audio.to-mp3",
      "label": "Audio to MP3",
      "group": "Audio",
      "kind": "command",
      "tool": "ffmpeg",
      "inputs": ["wav", "flac"],
      "output": {"name": "{input.stem}", "extension": "mp3"},
      "version": 1,
      "args": [
        {"key": "src", "flag": "-i", "type": "text", "default": "{input}", "use": "fixed"},
        {"key": "quality", "flag": "-q:a", "type": "int", "default": 2, "min": 0, "max": 9, "use": "always"},
        {"key": "dst", "flag": "", "type": "text", "default": "{output}", "use": "fixed"}
      ],
      "class": "my_file.MyOp"
    }

`args` (engine/args.py) is the whole command line of a `command` op, in order.  `output.name`
and text args are format strings over `input`, `output`, `op`, `values` and the args by key.
`class` is optional: "<stem of a .py file in the same folder>.<ClassName>" or a dotted
import path.

`values` names facts about the file the op uses and the app may already know (VALUES
below: the start timecode and rates).  The app passes the ones it has in JobSpec.values;
an op finds any missing one itself (convert.media.probe.file_values), so it runs the same
with or without them.  A `run()` can put what the app should keep about the run (the
timecode it used, warnings) in JobSpec.details.

Python:

    from convert import Op, register

    @register
    class BurnIn(Op):
        id = "video.burn-in-timecode"
        label = "Burn In Timecode"
        group = "Video"
        kind = "python"
        output = {"name": "{input.stem}.tc", "extension": "mov"}
        args = [{"key": "bitrate", "type": "text", "default": "20M"}]

        def run(self, spec, cancel, on_process, bitrate="20M", **args):
            ...

`kind` is "command" (the default: the engine runs the tool with the rendered args, or with
what `build_command(spec, **args)` returns when JSON cannot say it) or "python" (the op's
`run(spec, cancel, on_process, **args)` does the work and writes the output).  Entry points
get the values of the args that are on as keyword arguments, and must take **args.
Overriding `accepts` or `output_name` still works, but describe() then marks the op as
needing Python per file.

No PeelCore and no Qt here.
"""
import copy
import inspect
import os
from dataclasses import dataclass, field

from . import args as arglib

SCHEMA = 1

# What the engine puts in front of a command op's own arguments (the tool is ffmpeg-style).
# Ops must not repeat these.  engine/run.py and agent/trial.py use the same list.
TOOL_FLAGS = ("-nostdin", "-hide_banner", "-nostats", "-progress", "pipe:1", "-y")

KINDS = ("command", "python")
JSON_FIELDS = ("schema", "id", "label", "group", "kind", "tool", "inputs", "output", "version",
               "values", "args", "class")
OUTPUT_FIELDS = ("name", "extension")
# What an app may know about a file and pass in JobSpec.values (all strings):
VALUES = {
    "tc_start": "the start timecode, HH:MM:SS:FF (';' before FF for drop frame)",
    "tc_rate": "the exact rate the timecode counts at, e.g. 30000/1001",
    "video_rate": "the video's exact frame rate, e.g. 30000/1001",
}


class OpError(Exception):
    """An op could not do its work; the message is shown to the user as the job's error."""


@dataclass
class JobSpec:
    """Everything one run of an op needs, as plain data.

    input      full path of the source file
    output     full path of the TEMP file to write, not the final name
    tool_path  the tool's executable; "" for a built-in tool
    values     what the app knows about the file (VALUES; only names the op declares, none empty)
    args       {key: value} of the args that are on, typed, format fields filled in
    arg_list   the rendered command line pieces, every arg that is on, in order
    fields     the format objects: {"input": {...}, "output": {...}, "op": {...}, "values": {...}}
               (fields["output"]["fullpath"] is `output`; its other fields describe the final file)
    details    run() fills it: what the app keeps about the run
    """
    input: str
    output: str
    tool_path: str = ""
    values: dict = field(default_factory=dict)
    args: dict = field(default_factory=dict)
    arg_list: list = field(default_factory=list)
    fields: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)


def _takes_kwargs(fn):
    try:
        return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False


class Op:
    schema = SCHEMA
    id = ""
    label = ""
    group = ""           # required, never empty: "Audio", "Video", ...
    kind = "command"     # "command": the engine runs the tool; "python": run() does the work
    tool = "ffmpeg"
    inputs = ()          # accepted input extensions, no dot; empty or "*" = anything
    output = None        # {"name": format string (default "{input.stem}"), "extension": "mp4"}
    version = 1          # bump for changes the definition cannot show (an op's Python code)
    values = ()          # names from VALUES the app may pass in JobSpec.values
    args = ()            # arg definitions (engine/args.py), in command-line order

    def accepts(self, path):
        wanted = [e.lower().lstrip(".") for e in self.inputs]
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        return not wanted or "*" in wanted or ext in wanted

    def output_spec(self):
        """`output` with its defaults: {"name", "extension"}."""
        spec = self.output if isinstance(self.output, dict) else {}
        return {"name": spec.get("name", "{input.stem}"), "extension": spec.get("extension", "")}

    def output_name(self, input_path, settings=None):
        """The output file name (no folder) for `input_path`, with the args' values
        (args.resolve() form; None = the defaults).  Raises args.ArgError."""
        return arglib.output_name(self, input_path, settings)

    def definition(self):
        """Every field of the definition as plain values (what the fingerprint hashes)."""
        cls = type(self)
        out = {"schema": self.schema, "id": self.id, "label": self.label, "group": self.group,
               "kind": self.kind, "tool": self.tool, "inputs": list(self.inputs),
               "output": self.output_spec(), "version": self.version, "values": list(self.values),
               "args": copy.deepcopy(list(self.args or ()))}
        if cls is not Op:
            out["class"] = cls.__qualname__
        return out

    def describe(self):
        """This op as plain values, for an app that matches files itself.
        `python_accepts` / `python_output`: accepts() / output_name() is overridden, so
        `inputs` / `output` alone don't say which files or what name."""
        cls = type(self)
        return {
            "id": self.id, "label": self.label, "group": self.group, "kind": self.kind,
            "tool": self.tool, "version": self.version,
            "inputs": sorted({e.lower().lstrip(".") for e in self.inputs}),
            "values": list(self.values),
            "output": self.output_spec(),
            "args": arglib.arg_defs(self),
            "python_accepts": cls.accepts is not Op.accepts,
            "python_output": cls.output_name is not Op.output_name,
        }

    def build_command(self, spec, **args):
        """Arguments for the tool (not the executable itself): the rendered args."""
        return list(spec.arg_list)

    def run(self, spec, cancel, on_process=None, **args):
        """Only for "python" ops: do the work and write spec.output.

        Must not import PeelCore or Qt.  `cancel` is a threading.Event to check; pass
        every child process to `on_process(proc)` so cancel can terminate it.  Raise
        OpError with a user-readable message to fail."""
        raise NotImplementedError

    def unavailable(self):
        """Why this op cannot run in this build ("" when it can).  Checked in addition to
        the tool being installed."""
        return ""

    def problems(self):
        out = []
        if self.schema != SCHEMA:
            out.append("schema must be %d" % SCHEMA)
        if not self.id:
            out.append("no id")
        if not self.label:
            out.append("no label")
        if not isinstance(self.group, str) or not self.group.strip():
            out.append("no group")
        if self.kind not in KINDS:
            out.append("kind must be one of %s" % ", ".join(KINDS))
        if not self.tool:
            out.append("no tool")
        if self.output is not None and not isinstance(self.output, dict):
            out.append("output must be an object: {\"name\": ..., \"extension\": ...}")
            return out
        unknown = sorted(set(self.output or {}) - set(OUTPUT_FIELDS))
        if unknown:
            out.append("output: unknown field(s) %s" % ", ".join(unknown))
        spec = self.output_spec()
        if not isinstance(spec["name"], str) or not spec["name"]:
            out.append("output.name must be text")
        elif "/" in spec["name"] or "\\" in spec["name"]:
            out.append("output.name is a file name, not a path: " + spec["name"])
        ext = spec["extension"]
        if not isinstance(ext, str) or not ext:
            out.append("no output.extension")
        elif ext.startswith(".") or "/" in ext or "\\" in ext:
            out.append("output.extension is an extension without the dot: " + ext)
        unknown = [v for v in self.values if v not in VALUES]
        if unknown:
            out.append("unknown values: " + ", ".join(map(str, unknown)))
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 1:
            out.append("version must be a whole number, 1 or more")
        if not out:
            out += arglib.definition_problems(self)
        cls = type(self)
        if self.kind == "python":
            if cls.run is Op.run:
                out.append('kind is "python" but there is no run()')
            elif not _takes_kwargs(self.run):
                out.append("run() must take **args")
        elif cls.build_command is not Op.build_command:
            if not _takes_kwargs(self.build_command):
                out.append("build_command() must take **args")
        elif not self.args:
            out.append("no args: a command op's args are its command line")
        return out
