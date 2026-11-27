"""Op: one operation definition, "turn these file types into that, using this tool".

An op is declared in a JSON file, in a JSON file with a Python class for anything JSON
cannot say, or by a Python class alone (registry.py loads them).  A bad definition is
skipped and reported in `registry.problems`; it never stops the app.

JSON (one object, or a list of objects, per file):

    {
      "id": "video.to-mp4",
      "label": "Video to MP4 (H.264 + AAC)",
      "group": "Video",
      "tool": "ffmpeg",
      "inputs": ["mov", "mkv"],
      "output_ext": "mp4",
      "output": "{stem}.mp4",
      "version": 1,
      "command": ["-i", "{input}", "-c:v", "libx264", "-c:a", "aac", "{output}"],
      "class": "my_file.MyOp"
    }

`group` is required and must not be empty: the heading the op is listed under ("Video",
"Audio", ...).  `class` is optional: "<stem of a .py file in the same folder>.<ClassName>"
or a dotted import path.  `args` is reserved for user-settable arguments and ignored.

`output` names the file written, from the input's name: `{stem}` (the name without its
last extension), `{name}` (the whole file name), `{ext}` (its extension, no dot).  It is
optional; the default is "{stem}.<output_ext>".  A name only, no folder: the app decides
where it goes.  `version` (a whole number, default 1) is bumped when what the op writes
changes, so an app that keeps past runs knows they are out of date.

Which files and what name are data (`inputs`, `output`) so an app can match many files
without calling Python for each; registry.describe() gives them as plain values.

`values` names facts about the file the op uses and the app may already know (VALUES
below: the start timecode and rates).  The app passes the ones it has in JobSpec.values;
an op finds any missing one itself (convert.media.probe.file_values), so it runs the same
with or without them.  A `run()` can put what the app should keep about the run (the
timecode it used, warnings) in JobSpec.details.

Python:

    from convert import Op, register

    @register
    class Mp3(Op):
        id = "audio.to-mp3"
        label = "Audio to MP3"
        group = "Audio"
        inputs = ("wav", "flac")
        output_ext = "mp3"
        command = ("-i", "{input}", "-q:a", "2", "{output}")

`kind` is "command" (the default: the engine runs the tool with `command`, or with what
`build_command(spec)` returns when a list of arguments is not enough) or "python" (the
op's `run(spec, cancel, on_process)` does the work and writes the output; see
ops/ffprobe/info.py).  Overriding `accepts` or `output_name` still works, but describe()
then marks the op as needing Python per file.

No PeelCore and no Qt here.
"""
import os
from dataclasses import dataclass, field

# What the engine puts in front of a command op's own arguments (the tool is ffmpeg-style).
# Ops must not repeat these.  engine/run.py and agent/trial.py use the same list.
TOOL_FLAGS = ("-nostdin", "-hide_banner", "-nostats", "-progress", "pipe:1", "-y")

KINDS = ("command", "python")
JSON_FIELDS = ("id", "label", "group", "kind", "tool", "inputs", "output_ext", "output", "version",
               "values", "command", "args", "class")
# What an app may know about a file and pass in JobSpec.values (all strings):
VALUES = {
    "tc_start": "the start timecode, HH:MM:SS:FF (';' before FF for drop frame)",
    "tc_rate": "the exact rate the timecode counts at, e.g. 30000/1001",
    "video_rate": "the video's exact frame rate, e.g. 30000/1001",
}
OUTPUT_TOKENS = ("{stem}", "{name}", "{ext}")


class OpError(Exception):
    """An op could not do its work; the message is shown to the user as the job's error."""


@dataclass
class JobSpec:
    """Everything one run of an op needs, as plain data.  `output` is the temporary file to
    write.  `tool_path` is "" for a built-in tool.  `values`: what the app knows about the
    file (VALUES; only names the op declares).  `details`: filled by run() for the app's
    record of the run."""
    input: str
    output: str
    tool_path: str = ""
    values: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)


class Op:
    id = ""
    label = ""
    group = ""           # required, never empty: "Audio", "Video", ...
    kind = "command"     # "command": the engine runs the tool; "python": run() does the work
    tool = "ffmpeg"
    inputs = ()          # accepted input extensions, no dot; empty or "*" = anything
    output_ext = ""
    output = ""          # name template ({stem}, {name}, {ext}); "" = "{stem}.<output_ext>"
    version = 1          # bump when what it writes changes
    values = ()          # names from VALUES the app may pass in JobSpec.values
    command = ()         # tool arguments with {input} and {output}
    args = None          # reserved: arguments the user will be able to set

    def accepts(self, path):
        wanted = [e.lower().lstrip(".") for e in self.inputs]
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        return not wanted or "*" in wanted or ext in wanted

    def output_template(self):
        return self.output or "{stem}." + self.output_ext.lstrip(".")

    def output_name(self, input_path):
        name = os.path.basename(input_path)
        stem, ext = os.path.splitext(name)
        return (self.output_template().replace("{stem}", stem).replace("{name}", name)
                .replace("{ext}", ext.lstrip(".")))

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
            "output": self.output_template(),
            "python_accepts": cls.accepts is not Op.accepts,
            "python_output": cls.output_name is not Op.output_name,
        }

    def build_command(self, spec):
        """Arguments for the tool (not the executable itself)."""
        return [a.replace("{input}", spec.input).replace("{output}", spec.output) for a in self.command]

    def run(self, spec, cancel, on_process=None):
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
        if not self.output_ext and not self.output:
            out.append("no output_ext")
        if self.output:
            text = self.output
            for token in OUTPUT_TOKENS:
                text = text.replace(token, "")
            if "{" in text or "}" in text:
                out.append("output has an unknown {token}: " + self.output)
            if "/" in self.output or "\\" in self.output:
                out.append("output is a file name, not a path: " + self.output)
            if "{stem}" not in self.output and "{name}" not in self.output:
                out.append("output needs {stem} or {name}, or every input writes the same file")
        unknown = [v for v in self.values if v not in VALUES]
        if unknown:
            out.append("unknown values: " + ", ".join(map(str, unknown)))
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 1:
            out.append("version must be a whole number, 1 or more")
        if self.kind == "python":
            if type(self).run is Op.run:
                out.append('kind is "python" but there is no run()')
        elif type(self).build_command is Op.build_command:
            if not self.command:
                out.append("no command")
            else:
                text = " ".join(str(a) for a in self.command)
                for token in ("{input}", "{output}"):
                    if token not in text:
                        out.append("command has no " + token)
        return out
