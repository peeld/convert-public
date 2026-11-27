"""The tools an AI agent can call over MCP (see mcp/server.py for the protocol).

Pure Python (no PeelCore, no Qt), so they run in the app, in `python -m convert.agent.mcp.server`,
and in tests.  Every tool is a function taking the arguments dict and returning a
JSON-friendly value; it raises ToolError for a problem the agent should read and fix.

What an agent may and may not do is decided here, not in the prompt:

    * it writes only JSON definitions (args for a tool), never code
    * only tools listed in tools.json (ffmpeg) can be named
    * files go to  <user data>/userPython/ops/ai/<id>.json  and nowhere else
    * built-in ops and the person's own hand-written ones cannot be replaced
    * tests run in a temporary folder; the person's files are only ever read
"""
import hashlib
import json
import os
import re
import string
import subprocess
import tempfile
import threading
from pathlib import Path

from ..engine import args as arglib
from ..engine import tools
from ..engine.folders import shipped_dir, user_ops_dir
from ..engine.op import SCHEMA, TOOL_FLAGS
from ..engine.registry import OpRegistry, walk
from . import guide, trial

AI_FOLDER = "ai"                    # userPython/ops/ai/: what agents saved
_ID = re.compile(r"^[a-z][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$")
_EXT = re.compile(r"^[a-z0-9]{1,10}$")
_PATHY = re.compile(r"^([A-Za-z]:[\\/]|[\\/]|~)|(^|[\\/])\.\.([\\/]|$)|^file:", re.I)
_PY_ID = re.compile(r"^\s*id\s*=\s*[\"']([^\"']+)[\"']", re.M)
_ALLOWED_FIELDS = ("schema", "id", "label", "group", "tool", "inputs", "output", "args")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_lock = threading.RLock()          # one save/delete/test at a time
_tested = {}                       # fingerprint -> summary of the passing test, this session only


class ToolError(Exception):
    """A problem the agent can act on; the message goes back to it as the tool's result."""


# ---- reading what exists -----------------------------------------------------------------
def _json_registry(folder):
    reg = OpRegistry()
    folder = Path(folder)
    if folder.is_dir():
        for path in walk(folder, "*.json"):
            reg.load_json_file(path)     # JSON only: never execute a .py from this thread
    return reg


def _py_ids(folder):
    ids = set()
    folder = Path(folder)
    if folder.is_dir():
        for path in walk(folder, "*.py"):
            try:
                ids.update(_PY_ID.findall(path.read_text(encoding="utf-8")))
            except OSError:
                pass
    return ids


def shipped_ids():
    return set(_json_registry(shipped_dir()).all_ids()) | _py_ids(shipped_dir())


def _user_hand_ids():
    """Ids from the person's own files (anything not made by an agent)."""
    ids = _py_ids(user_ops_dir())
    folder = user_ops_dir()
    if folder.is_dir():
        for path in walk(folder, "*.json"):
            if path.relative_to(folder).parts[0] == AI_FOLDER:
                continue
            reg = OpRegistry()
            reg.load_json_file(path)
            ids.update(reg.all_ids())
    return ids


def ai_dir():
    """Where ops an agent saved live: <user data>/userPython/ops/ai/."""
    return user_ops_dir() / AI_FOLDER


def ai_path(op_id):
    return ai_dir() / (op_id + ".json")


def ai_ops():
    """The ops agents saved: [{id, label, group, path}], by label."""
    out = []
    folder = ai_dir()
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            reg = OpRegistry()
            reg.load_json_file(path)
            for op in reg.all():
                out.append({"id": op.id, "label": op.label, "group": op.group, "path": str(path)})
    return sorted(out, key=lambda c: c["label"].lower())


def _summary(op, origin):
    return {"id": op.id, "label": op.label, "group": op.group, "tool": op.tool,
            "inputs": list(op.inputs), "output": op.output_spec(), "args": arglib.arg_defs(op),
            "origin": origin}


def _all_ops():
    shipped = _json_registry(shipped_dir())
    user = _json_registry(user_ops_dir())
    ai_ids = {c["id"] for c in ai_ops()}
    items = {c.id: _summary(c, "built-in") for c in shipped.all()}
    for c in user.all():
        items[c.id] = _summary(c, "made by an AI agent" if c.id in ai_ids else "written by the person")
    return sorted(items.values(), key=lambda c: (c["group"].lower(), c["label"].lower()))


# ---- tools --------------------------------------------------------------------------------
def get_authoring_guide(args):
    return guide.guide()


def list_ops(args):
    query = str(args.get("query") or "").lower()
    group = str(args.get("group") or "").lower()
    items = [c for c in _all_ops()
             if (not group or c["group"].lower() == group)
             and (not query or query in (c["id"] + " " + c["label"] + " " + " ".join(c["inputs"])
                                         + " " + c["output"]["extension"]).lower())]
    return {"count": len(items), "ops": items,
            "note": "Ops written in code (for example metadata extraction) are not listed."}


def get_op(args):
    wanted = str(args.get("id") or "")
    for c in _all_ops():
        if c["id"] == wanted:
            return c
    raise ToolError("no op with id %r (try list_ops)" % wanted)


def list_tools(args):
    out = []
    for name, entry in sorted(tools.manifest().items()):
        if tools.builtin(name):
            out.append({"name": name, "installed": True, "builtin": True, "path": "",
                        "usable_in_ops": False,
                        "note": "built into the app (a Python library); only its own built-in operations use it"})
            continue
        path = tools.find(name)
        out.append({"name": name, "installed": bool(path), "builtin": False, "path": path or "",
                    "usable_in_ops": not entry.get("bundled_with"),
                    "note": ("ships inside %s; use for inspecting files, not as an op tool"
                             % entry["bundled_with"]) if entry.get("bundled_with") else ""})
    return out


_CAPS = {"encoders": "-encoders", "decoders": "-decoders", "muxers": "-muxers", "demuxers": "-demuxers",
         "filters": "-filters", "formats": "-formats", "pix_fmts": "-pix_fmts", "version": "-version"}


def tool_capabilities(args):
    tool = str(args.get("tool") or "ffmpeg")
    what = str(args.get("what") or "")
    if tool != "ffmpeg":
        raise ToolError("only ffmpeg can be inspected for now")
    if what not in _CAPS:
        raise ToolError("what must be one of: " + ", ".join(sorted(_CAPS)))
    exe = tools.find("ffmpeg")
    if not exe:
        raise ToolError("ffmpeg is not installed yet; ask the person to open %s and let it install ffmpeg" % guide.app_name())
    try:
        proc = subprocess.run([exe, "-hide_banner", _CAPS[what]], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
                              creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError("could not run ffmpeg: %s" % exc)
    lines = proc.stdout.decode("utf-8", "replace").splitlines()
    contains = str(args.get("contains") or "").lower()
    if contains:
        lines = [l for l in lines if contains in l.lower()]
    limit = max(1, min(int(args.get("limit") or 60), 300))
    shown = lines[:limit]
    return {"what": what, "contains": contains, "matches": len(lines),
            "lines": shown, "truncated": len(lines) > len(shown)}


# ---- validating and saving ----------------------------------------------------------------
def _definition(args, key="definition"):
    value = args.get(key)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise ToolError("%s is not valid JSON: %s" % (key, exc))
    if not isinstance(value, dict):
        raise ToolError("%s must be a JSON object like the example in get_authoring_guide" % key)
    return value


def _normalise(entry):
    entry = dict(entry)
    for key in ("id", "label", "group", "tool"):
        if isinstance(entry.get(key), str):
            entry[key] = entry[key].strip()
    if isinstance(entry.get("id"), str):
        entry["id"] = entry["id"].lower()
    if isinstance(entry.get("output"), dict) and isinstance(entry["output"].get("extension"), str):
        entry["output"] = dict(entry["output"], extension=entry["output"]["extension"].strip().lower().lstrip("."))
    if isinstance(entry.get("inputs"), list):
        entry["inputs"] = [e.lower().lstrip(".") if isinstance(e, str) else e for e in entry["inputs"]]
    entry.setdefault("tool", "ffmpeg")
    entry.setdefault("schema", SCHEMA)
    return entry


def _arg_texts(arg):
    """The texts of one arg an agent wrote that end up on the command line."""
    out = [arg.get("flag")] if arg.get("flag") else []
    if arg.get("type") == "text":
        out.append(arg.get("default", ""))
    elif arg.get("type") == "choice":
        out += list(arg.get("choices", ()))
    return [t for t in out if isinstance(t, str)]


def _check_args(op, problems, warnings):
    """Rules for an AI-written op's args, on top of the engine's checks."""
    outputs = 0
    has_input = False
    for arg in arglib.arg_defs(op):
        texts = _arg_texts(arg)
        refs = []
        for text in texts:
            refs += arglib.references(text)
            if text in TOOL_FLAGS:
                problems.append("arg %r must not use %r: the app adds that itself" % (arg["key"], text))
            bare = "".join(lit for lit, _, _, _ in string.Formatter().parse(text))
            if _PATHY.search(bare):
                problems.append("arg %r: %r looks like a file path; use only {input} and {output}" % (arg["key"], text))
        writes = [r for r in refs if r[0] == "output" and r[1] in (None, "fullpath")]
        if writes:
            outputs += len(writes)
            if arg["use"] != "fixed":
                problems.append("arg %r writes {output}: make it \"use\": \"fixed\"" % arg["key"])
        if any(r[0] == "input" and r[1] in (None, "fullpath") for r in refs):
            has_input = True
            if arg["use"] != "fixed":
                problems.append("arg %r reads {input}: make it \"use\": \"fixed\"" % arg["key"])
            if op.tool == "ffmpeg" and arg["flag"] != "-i":
                warnings.append("arg %r reads {input} without the flag '-i'; ffmpeg needs '-i'" % arg["key"])
    if outputs != 1:
        problems.append("{output} must appear exactly once, in a fixed arg at the end (\"flag\": \"\")")
    if not has_input:
        warnings.append("no arg reads {input}: ffmpeg needs {\"key\": \"src\", \"flag\": \"-i\", "
                        "\"type\": \"text\", \"default\": \"{input}\", \"use\": \"fixed\"}")


def check_definition(entry):
    """-> (problems, warnings, normalised entry, Op or None)."""
    problems, warnings = [], []
    entry = _normalise(entry)
    for key in sorted(set(entry) - set(_ALLOWED_FIELDS)):
        problems.append("field %r is not allowed (allowed: %s)" % (key, ", ".join(_ALLOWED_FIELDS)))
    if problems:
        return problems, warnings, entry, None
    reg = OpRegistry()
    reg.add_json(entry, "definition")
    problems += [p.replace("definition: ", "").replace(" (definition)", "") for p in reg.problems]
    op = reg.get(entry.get("id")) if not problems else None
    cid = entry.get("id")
    if isinstance(cid, str) and not _ID.match(cid):
        problems.append("id %r should look like 'category.what', lowercase letters, digits and hyphens "
                        "(example: video.to-gif)" % cid)
    if op is None:
        return problems, warnings, entry, None
    usable = {n for n, e in tools.manifest().items() if not e.get("bundled_with") and not tools.builtin(n)}
    if op.tool not in usable:
        problems.append("tool %r is not available to ops; use one of: %s"
                        % (op.tool, ", ".join(sorted(usable)) or "(none)"))
    ext = op.output_spec()["extension"]
    if not _EXT.match(ext):
        problems.append("output.extension %r must be a plain extension like 'mp3'" % ext)
    for ext in op.inputs:
        if ext != "*" and not _EXT.match(ext):
            problems.append("input extension %r must be a plain extension like 'wav'" % ext)
    if len(op.label) > 80:
        problems.append("label is too long (80 characters at most)")
    _check_args(op, problems, warnings)
    if cid in shipped_ids():
        problems.append("id %r belongs to a built-in op and cannot be replaced; pick another id" % cid)
    elif cid in _user_hand_ids():
        problems.append("id %r belongs to an op the person wrote by hand; pick another id" % cid)
    if not tools.available(op.tool):
        warnings.append("%s is not installed on this computer yet, so it cannot be tested or used until it is"
                        % op.tool)
    return problems, warnings, entry, op


def _fingerprint(entry):
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode("utf-8")).hexdigest()


def validate_op(args):
    problems, warnings, entry, _ = check_definition(_definition(args))
    return {"ok": not problems, "problems": problems, "warnings": warnings}


def test_op(args):
    warnings = []
    if args.get("id") and not args.get("definition"):
        wanted = str(args["id"])
        reg = _json_registry(shipped_dir())
        reg2 = _json_registry(user_ops_dir())
        op = reg2.get(wanted) or reg.get(wanted)
        if op is None:
            raise ToolError("no JSON op with id %r" % wanted)
        entry = None
    else:
        problems, warnings, entry, op = check_definition(_definition(args))
        if problems:
            return {"ok": False, "stage": "validation", "problems": problems, "warnings": warnings}
    timeout = max(5.0, min(float(args.get("timeout_seconds") or 60), 300.0))
    given = args.get("input_path")
    with _lock, tempfile.TemporaryDirectory(prefix=guide.app_slug() + "-sample-") as sample_dir:
        try:
            if given:
                source = str(given)
                if not op.accepts(source):
                    warnings.append("input_path does not have one of the extensions this op accepts")
            else:
                source, extra = trial.make_sample(op, sample_dir)
                warnings += extra
            result = trial.run_trial(op, source, timeout)
        except trial.TrialError as exc:
            raise ToolError(str(exc))
    result["warnings"] = warnings
    if entry is not None and result.get("ok"):
        with _lock:
            _tested[_fingerprint(entry)] = _test_summary(result)
    result["next"] = ("Works. Call save_op with the same definition." if result.get("ok")
                      else "Failed. Read 'messages', change one thing, and test again.")
    return result


def _test_summary(result):
    out = result.get("output") or {}
    return {"seconds": result.get("seconds"), "output_bytes": out.get("bytes"),
            "output_name": out.get("name"), "streams": out.get("streams", []),
            "container": out.get("container")}


def propose_op(args):
    """For the in-app agent only (never offered over MCP): check a definition that has passed
    test_op and hand it back for the person to approve.  Writes nothing."""
    problems, warnings, entry, op = check_definition(_definition(args))
    if problems:
        raise ToolError("cannot propose yet; fix these first: " + "; ".join(problems))
    with _lock:
        tested = _tested.get(_fingerprint(entry))
    if tested is None:
        raise ToolError("this exact definition has not passed test_op yet; test it first, "
                        "and propose only the definition that passed")
    out = {key: entry[key] for key in _ALLOWED_FIELDS if key in entry}
    if not out.get("inputs"):
        out.pop("inputs", None)
    return {"proposed": True, "definition": out, "test": tested, "warnings": warnings,
            "replaces": ai_path(entry["id"]).is_file(),
            "note": "Shown to the person, who will choose Add or Discard. Do not say it is saved."}


def save_op(args):
    problems, warnings, entry, op = check_definition(_definition(args))
    if problems:
        raise ToolError("not saved; fix these first: " + "; ".join(problems))
    with _lock:
        path = ai_path(entry["id"])
        if path.exists() and not args.get("overwrite"):
            raise ToolError("you already saved %r; pass overwrite=true to replace it" % entry["id"])
        out = {key: entry[key] for key in _ALLOWED_FIELDS if key in entry}
        if not out.get("inputs"):
            out.pop("inputs", None)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)
        tested = _fingerprint(entry) in _tested
    if not tested:
        warnings.append("this exact definition was not tested successfully in this session; "
                        "run test_op to be sure it works")
    return {"saved": True, "id": entry["id"], "label": entry["label"], "file": str(path),
            "warnings": warnings,
            "tell_the_person": "'%s' is now in the app's operation list under '%s' (press Reload "
                               "if it has not appeared after a few seconds)." % (entry["label"], entry["group"])}


def delete_op(args):
    wanted = str(args.get("id") or "")
    with _lock:
        path = ai_path(wanted)
        if not _ID.match(wanted) or not path.is_file():
            raise ToolError("%r is not an op made by an agent; only those can be deleted "
                            "(see list_ops, origin 'made by an AI agent')" % wanted)
        path.unlink()
    return {"deleted": wanted}


# ---- registry ------------------------------------------------------------------------------
def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


_DEF = {"type": "object", "description": "An op, schema 1: schema, id, label, group, tool, inputs, output, args "
        "(see get_authoring_guide).", "properties": {
            "schema": {"type": "integer", "enum": [SCHEMA]},
            "id": {"type": "string"}, "label": {"type": "string"}, "group": {"type": "string"},
            "tool": {"type": "string"}, "inputs": {"type": "array", "items": {"type": "string"}},
            "output": {"type": "object", "properties": {"name": {"type": "string"}, "extension": {"type": "string"}}},
            "args": {"type": "array", "items": {"type": "object"}}}}

ACTIONS = [
    {"name": "get_authoring_guide", "fn": get_authoring_guide, "readOnly": True,
     "description": "READ THIS FIRST. How to write an op (an entry in the app's operation list): JSON format, rules for the "
                    "args (its command line), ffmpeg tips and the workflow.",
     "schema": _obj({})},
    {"name": "list_ops", "fn": list_ops, "readOnly": True,
     "description": "List the ops the app already has (id, label, group, inputs, output, args). "
                    "Use it to reuse group names, avoid duplicates and copy the style.",
     "schema": _obj({"query": {"type": "string", "description": "optional text to look for"},
                     "group": {"type": "string", "description": "optional group name, e.g. Audio"}})},
    {"name": "get_op", "fn": get_op, "readOnly": True,
     "description": "One op's full definition by id.",
     "schema": _obj({"id": {"type": "string"}}, ["id"])},
    {"name": "list_tools", "fn": list_tools, "readOnly": True,
     "description": "The programs the app can run (ffmpeg...) and whether they are installed.",
     "schema": _obj({})},
    {"name": "tool_capabilities", "fn": tool_capabilities, "readOnly": True,
     "description": "Ask the installed ffmpeg what it supports, so you do not use a codec it lacks. "
                    "Example: what='encoders', contains='opus'.",
     "schema": _obj({"tool": {"type": "string", "enum": ["ffmpeg"]},
                     "what": {"type": "string", "enum": sorted(_CAPS)},
                     "contains": {"type": "string", "description": "only lines containing this text"},
                     "limit": {"type": "integer", "description": "max lines (default 60)"}}, ["what"])},
    {"name": "validate_op", "fn": validate_op, "readOnly": True,
     "description": "Check a draft definition without running or saving it. Returns problems and warnings.",
     "schema": _obj({"definition": _DEF}, ["definition"])},
    {"name": "test_op", "fn": test_op, "readOnly": True,
     "description": "Run a draft (or an existing op by id) on a generated sample file in a temporary "
                    "folder, and report the exit code, ffmpeg's last messages and what the output is. "
                    "Nothing is saved and no user file is changed. Do this until it works, then save.",
     "schema": _obj({"definition": _DEF, "id": {"type": "string", "description": "test an existing JSON op instead"},
                     "input_path": {"type": "string", "description": "optional real file to use as input (only read)"},
                     "timeout_seconds": {"type": "number"}})},
    {"name": "save_op", "fn": save_op, "readOnly": False,
     "description": "Save an op so it appears in the app's operation list. Saved on this computer only. "
                    "Use overwrite=true to replace one you saved before.",
     "schema": _obj({"definition": _DEF, "overwrite": {"type": "boolean"}}, ["definition"])},
    {"name": "delete_op", "fn": delete_op, "readOnly": False,
     "description": "Delete an op that an agent saved earlier (never built-in or hand-written ones).",
     "schema": _obj({"id": {"type": "string"}}, ["id"])},
]

BY_NAME = {t["name"]: t for t in ACTIONS}

# What the in-app agent may call: everything that only reads or tests, plus propose_op.
# It has no save or delete: only the person's Add button saves.
PROPOSE_ACTION = {"name": "propose_op", "fn": propose_op, "readOnly": True,
                "description": "Show the finished op to the person for approval. Call it once, with "
                               "exactly the definition that just passed test_op. It does not save; "
                               "the person chooses Add or Discard.",
                "schema": _obj({"definition": _DEF}, ["definition"])}
AGENT_ACTIONS = [t for t in ACTIONS if t["readOnly"]] + [PROPOSE_ACTION]
AGENT_BY_NAME = {t["name"]: t for t in AGENT_ACTIONS}
