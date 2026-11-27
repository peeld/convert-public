"""Args: the settings of an op, and the format fields that fill in its text.

An arg is one entry of an op's `args` list (AGENTS.md section 2.1):

    {"key": "crf", "flag": "-crf", "type": "int", "default": 23, "min": 0, "max": 51, "use": "always"}

    normalize(arg)              the arg with every field filled in (flag, use, default, true/false)
    definition_problems(op)     what is wrong with an op's args and format strings
    resolve(op, given)          {key: {"on", "value"}} for every arg, from stored or job values
    fill(op, settings, ...)     the format objects, each arg's text, the typed values, the argv pieces
    output_name(op, path, ...)  the output file name (output.name + "." + output.extension)
    fingerprint(op, settings)   a hash of the whole definition and the values: "is a past run out of date?"
    load(op_id) / save(op_id, settings)   the user's values, <user data>/op_args.json

Format fields are Python str.format syntax over plain data: `{input.stem}`, `{crf.value}`,
`{output}` (an object's main field).  Indexing, conversions, format specs and deeper paths are
errors, so a definition cannot reach into Python.

No PeelCore and no Qt here.
"""
import hashlib
import json
import keyword
import math
import os
import string

TYPES = ("arg", "bool", "text", "int", "float", "choice")
USES = ("on", "off", "always", "fixed")
ARG_FIELDS = ("key", "flag", "type", "default", "use", "true", "false", "choices", "min", "max", "label")
RESERVED = ("input", "output", "op", "values", "spec", "cancel", "on_process")

# The format objects other than the args: their fields, and the field `{object}` alone means.
PATH_FIELDS = ("fullpath", "dir", "basename", "stem", "extension")
OBJECTS = {
    "input": (PATH_FIELDS, "fullpath"),
    "output": (PATH_FIELDS, "fullpath"),
    "op": (("id", "label", "version"), "id"),
    "values": (("tc_start", "tc_rate", "video_rate"), None),
}
ARG_OBJECT_FIELDS = (("value", "flag"), "value")

STORE_NAME = "op_args.json"


class ArgError(ValueError):
    """A bad arg value or format string; the message is fit to show."""


# ---- one arg ------------------------------------------------------------------------------
def normalize(arg):
    """The arg with its defaults filled in.  Assumes a dict with a string key."""
    out = dict(arg)
    out.setdefault("flag", "-" + str(out.get("key", "")))
    out.setdefault("use", "on")
    kind = out.get("type")
    if kind == "text":
        out.setdefault("default", "")
    if kind == "bool":
        out.setdefault("true", "1")
        out.setdefault("false", "0")
    return out


def arg_defs(op):
    """The op's args, normalised, in order."""
    return [normalize(a) for a in (op.args or ()) if isinstance(a, dict)]


def editable(op):
    """True when the op has an arg the user can change (anything not `fixed`)."""
    return any(a["use"] != "fixed" for a in arg_defs(op))


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def coerce(arg, value):
    """`value` as the arg's type, or raise ArgError.  Accepts what JSON and an editor give:
    numbers or their text, true/false, strings."""
    kind = arg["type"]
    if kind == "arg":
        return True
    if kind == "bool":
        if isinstance(value, bool):
            return value
        raise ArgError("%s must be true or false" % arg["key"])
    if kind in ("text", "choice"):
        if not isinstance(value, str):
            raise ArgError("%s must be text" % arg["key"])
        if kind == "choice" and value not in arg.get("choices", ()):
            raise ArgError("%s must be one of %s" % (arg["key"], ", ".join(map(str, arg.get("choices", ())))))
        return value
    try:
        if isinstance(value, bool):
            raise ValueError
        if kind == "int":
            if isinstance(value, float):
                if not value.is_integer():
                    raise ValueError
                value = int(value)
            number = value if isinstance(value, int) else int(str(value).strip())
        else:
            number = float(value) if _is_number(value) else float(str(value).strip())
            if not math.isfinite(number):
                raise ValueError
    except (TypeError, ValueError):
        raise ArgError("%s must be %s" % (arg["key"], "a whole number" if kind == "int" else "a number")) from None
    low, high = arg.get("min"), arg.get("max")
    if (low is not None and number < low) or (high is not None and number > high):
        raise ArgError("%s must be between %s and %s" % (
            arg["key"], "-" if low is None else low, "-" if high is None else high))
    return number


def text(arg, value):
    """The arg's value as command-line text, before format fields are filled in."""
    kind = arg["type"]
    if kind == "arg":
        return ""
    if kind == "bool":
        return arg["true"] if value else arg["false"]
    if kind == "float" and float(value).is_integer():
        return str(int(value)) if abs(value) < 1e15 else repr(float(value))
    return str(value)


# ---- format strings -----------------------------------------------------------------------
def references(template, where="format string"):
    """[(object, field or None)] a format string uses, in order.  Raises ArgError when it is
    not one-level `{object}` / `{object.field}` syntax."""
    refs = []
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise ArgError("%s %r: %s" % (where, template, exc)) from None
    for _, name, spec, conversion in parsed:
        if name is None:
            continue
        if conversion is not None or spec:
            raise ArgError("%s %r: no conversions or format specs (!r, :>5) in {%s}" % (where, template, name))
        if not name:
            raise ArgError("%s %r: empty {} (write {input.stem}, {crf.value}, ...)" % (where, template))
        if "[" in name or "]" in name:
            raise ArgError("%s %r: no indexing in {%s}" % (where, template, name))
        parts = name.split(".")
        if len(parts) > 2 or not all(parts):
            raise ArgError("%s %r: {%s} must be {object} or {object.field}" % (where, template, name))
        refs.append((parts[0], parts[1] if len(parts) == 2 else None))
    return refs


def _check_ref(obj, field, arg_keys, where, template):
    if obj in OBJECTS:
        fields, main = OBJECTS[obj]
    elif obj in arg_keys:
        fields, main = ARG_OBJECT_FIELDS
    else:
        raise ArgError("%s %r: unknown object {%s} (objects: %s, and the arg keys)"
                       % (where, template, obj, ", ".join(OBJECTS)))
    if field is None and main is None:
        raise ArgError("%s %r: {%s} needs a field, e.g. {%s.%s}" % (where, template, obj, obj, fields[0]))
    if field is not None and field not in fields:
        raise ArgError("%s %r: {%s} has no field %r (fields: %s)" % (where, template, obj, field, ", ".join(fields)))


def _uses(template_refs, arg_keys):
    """The arg keys a list of references reads."""
    return {obj for obj, _ in template_refs if obj in arg_keys}


def _loop(graph):
    """An arg key on a dependency loop in {key: {keys it uses}}, or None."""
    state = {}

    def visit(key):
        state[key] = 1
        for dep in graph.get(key, ()):
            if state.get(dep) == 1 or (state.get(dep) is None and visit(dep)):
                return True
        state[key] = 2
        return False

    for key in graph:
        if state.get(key) is None and visit(key):
            return [k for k, s in state.items() if s == 1][-1]
    return None


def _uses_output(key, graph, direct):
    """True when arg `key` uses the output object, directly or through other args."""
    seen, todo = set(), [key]
    while todo:
        k = todo.pop()
        if k in seen:
            continue
        seen.add(k)
        if direct.get(k):
            return True
        todo += graph.get(k, ())
    return False


# ---- checking a definition ----------------------------------------------------------------
def arg_problems(args):
    """Problems with an `args` list on its own (not its format strings)."""
    if not isinstance(args, (list, tuple)):
        return ["args must be a list"]
    out, seen = [], set()
    for n, raw in enumerate(args):
        where = "arg %d" % (n + 1)
        if not isinstance(raw, dict):
            out.append("%s is not an object" % where)
            continue
        key = raw.get("key")
        if not isinstance(key, str) or not key.isidentifier() or not key.isascii():
            out.append("%s: key %r must be an identifier (letters, digits, _)" % (where, key))
            continue
        where = "arg %r" % key
        if keyword.iskeyword(key):
            out.append("%s: key is a Python keyword" % where)
        if key in RESERVED:
            out.append("%s: key is reserved (%s)" % (where, ", ".join(RESERVED)))
        if key in seen:
            out.append("%s: key is used twice" % where)
        seen.add(key)
        unknown = sorted(set(raw) - set(ARG_FIELDS))
        if unknown:
            out.append("%s: unknown field(s) %s" % (where, ", ".join(unknown)))
        kind = raw.get("type")
        if kind not in TYPES:
            out.append("%s: type must be one of %s" % (where, ", ".join(TYPES)))
            continue
        arg = normalize(raw)
        if not isinstance(arg["flag"], str):
            out.append("%s: flag must be text" % where)
        elif kind == "arg" and arg["flag"] == "":
            out.append('%s: an "arg" with flag "" would put nothing on the command line' % where)
        if arg["use"] not in USES:
            out.append("%s: use must be one of %s" % (where, ", ".join(USES)))
        if "label" in raw and not isinstance(raw["label"], str):
            out.append("%s: label must be text" % where)
        if ("true" in raw or "false" in raw) and kind != "bool":
            out.append('%s: "true" / "false" are only for type bool' % where)
        if kind == "bool":
            if not (isinstance(arg["true"], str) and isinstance(arg["false"], str)):
                out.append('%s: "true" and "false" must be text' % where)
            elif arg["true"] == arg["false"]:
                out.append('%s: "true" and "false" must differ' % where)
        if "choices" in raw and kind != "choice":
            out.append('%s: "choices" is only for type choice' % where)
        if kind == "choice":
            choices = raw.get("choices")
            if not (isinstance(choices, list) and choices and all(isinstance(c, str) for c in choices)):
                out.append("%s: choices must be a list of text" % where)
                continue
        if ("min" in raw or "max" in raw) and kind not in ("int", "float"):
            out.append('%s: "min" / "max" are only for int and float' % where)
        if kind in ("int", "float"):
            bad = [b for b in ("min", "max") if b in raw and not _is_number(raw[b])]
            if bad:
                out.append("%s: %s must be a number" % (where, " and ".join(bad)))
                continue
            if "min" in raw and "max" in raw and raw["min"] > raw["max"]:
                out.append("%s: min is more than max" % where)
        if kind == "arg":
            if "default" in raw:
                out.append('%s: an "arg" has no default' % where)
            continue
        if kind != "text" and "default" not in raw:
            out.append("%s: needs a default" % where)
            continue
        try:
            coerce(arg, arg["default"])
        except ArgError as exc:
            out.append("%s: default: %s" % (where, str(exc).replace(key + " ", "", 1)))
    return out


def definition_problems(op):
    """Problems with an op's args and with every format string it has (output.name and the
    text defaults): unknown objects or fields, loops, an output.name that uses the output."""
    args = op.args or ()
    out = arg_problems(args)
    if out:
        return out
    defs = arg_defs(op)
    keys = {a["key"] for a in defs}
    graph, uses_output = {}, {}
    for arg in defs:
        if arg["type"] != "text":
            graph[arg["key"]] = set()
            continue
        where = "arg %r" % arg["key"]
        try:
            refs = references(arg["default"], where)
            for obj, field in refs:
                _check_ref(obj, field, keys, where, arg["default"])
        except ArgError as exc:
            out.append(str(exc))
            continue
        graph[arg["key"]] = _uses(refs, keys)
        uses_output[arg["key"]] = any(obj == "output" for obj, _ in refs)
        if arg["key"] in graph[arg["key"]]:
            out.append("%s uses itself" % where)
    if out:
        return out
    looped = _loop(graph)
    if looped:
        return ["arg %r is on a loop of args that use each other" % looped]
    name = op.output_spec().get("name")
    if isinstance(name, str):
        try:
            refs = references(name, "output.name")
            for obj, field in refs:
                _check_ref(obj, field, keys, "output.name", name)
                if obj == "output":
                    raise ArgError("output.name %r uses the output it names" % name)
                if obj == "input" and field in (None, "fullpath", "dir"):
                    raise ArgError("output.name %r: {input%s} is a folder; use {input.stem} or {input.basename}"
                                   % (name, "." + field if field else ""))
                if obj in keys and _uses_output(obj, graph, uses_output):
                    raise ArgError("output.name %r uses {%s}, which uses the output" % (name, obj))
            if not any(obj == "input" or obj in keys for obj, _ in refs):
                raise ArgError("output.name %r does not use the input: every file would write the same name"
                               % name)
        except ArgError as exc:
            out.append(str(exc))
    return out


# ---- values -------------------------------------------------------------------------------
def resolve(op, given=None, strict=False):
    """{key: {"on": bool, "value": typed}} for every arg of `op`, from `given` (the same shape;
    the job's or the stored values).  Missing keys take the definition's default and `use`.
    A value that does not fit is ignored (strict=False: a stored value after the definition
    changed) or raises ArgError (strict=True: a job's values)."""
    given = given if isinstance(given, dict) else {}
    out, problems = {}, []
    for arg in arg_defs(op):
        key, use = arg["key"], arg["use"]
        on = use != "off"
        value = arg.get("default")
        entry = given.get(key) if use != "fixed" else None
        if isinstance(entry, dict):
            if use in ("on", "off") and isinstance(entry.get("on"), bool):
                on = entry["on"]
            if "value" in entry and arg["type"] != "arg":
                try:
                    value = coerce(arg, entry["value"])
                except ArgError as exc:
                    problems.append(str(exc))
        elif entry is not None:
            problems.append("%s: not an {on, value} object" % key)
        if arg["type"] == "arg":
            value = True
        out[key] = {"on": on, "value": value}
    unknown = sorted(set(given) - {a["key"] for a in arg_defs(op)})
    if unknown:
        problems.append("unknown arg(s) %s" % ", ".join(unknown))
    if strict and problems:
        raise ArgError("; ".join(problems))
    return out


def stored_form(op, settings):
    """What op_args.json keeps for `settings`: only what differs from the definition, never a
    `fixed` arg, and only the value of an `always` one."""
    out = {}
    for arg in arg_defs(op):
        key, use = arg["key"], arg["use"]
        if use == "fixed" or key not in settings:
            continue
        entry = {}
        on = bool(settings[key].get("on"))
        if use in ("on", "off") and on != (use == "on"):
            entry["on"] = on
        if arg["type"] != "arg" and settings[key].get("value") != arg.get("default"):
            entry["value"] = settings[key].get("value")
        if entry:
            out[key] = entry
    return out


def job_form(op, settings):
    """The values a job keeps (its `args` property, as JSON): every arg the user can set."""
    return {a["key"]: dict(settings[a["key"]]) for a in arg_defs(op)
            if a["use"] != "fixed" and a["key"] in settings}


def path_fields(path):
    """The fields of an `input` / `output` object for `path`."""
    path = path or ""
    basename = os.path.basename(path)
    stem, ext = os.path.splitext(basename)
    return {"fullpath": path, "dir": os.path.dirname(path), "basename": basename, "stem": stem,
            "extension": ext[1:]}


class _Filler:
    """Fills in format strings over the objects, each arg after the args it uses."""

    def __init__(self, op, settings, objects):
        self.defs = {a["key"]: a for a in arg_defs(op)}
        self.settings = settings
        self.objects = objects          # "output" absent while output.name is filled in
        self.done = {}

    def arg_value(self, key, stack=()):
        if key in self.done:
            return self.done[key]
        if key in stack:
            raise ArgError("arg %r is on a loop of args that use each other" % key)
        arg, entry = self.defs[key], self.settings[key]
        if not entry["on"]:
            result = ""
        elif arg["type"] == "text":
            result = self.format(entry["value"], "arg %r" % key, stack + (key,))
        else:
            result = text(arg, entry["value"])
        self.done[key] = result
        return result

    def format(self, template, where, stack=()):
        refs = iter(references(template, where))        # also rejects !r, :spec, [i], a.b.c
        pieces = []
        for literal, name, _, _ in string.Formatter().parse(template):
            pieces.append(literal)
            if name is None:
                continue
            obj, field = next(refs)
            if obj in self.defs:
                _check_ref(obj, field, self.defs, where, template)
                pieces.append(self.defs[obj]["flag"] if field == "flag" else self.arg_value(obj, stack))
            elif obj == "output" and "output" not in self.objects:
                raise ArgError("%s %r uses the output, which is not known yet" % (where, template))
            else:
                _check_ref(obj, field, self.defs, where, template)
                fields, main = OBJECTS[obj]
                pieces.append(str(self.objects[obj].get(field or main, "")))
        return "".join(pieces)


def _objects(op, source, values):
    return {
        "input": path_fields(source),
        "op": {"id": op.id, "label": op.label, "version": op.version},
        "values": {name: (values or {}).get(name) or "" for name in OBJECTS["values"][0]},
    }


def output_name(op, source, settings=None, values=None):
    """The output file name for `source` (no folder): output.name filled in, plus the extension."""
    settings = settings if settings is not None else resolve(op)
    spec = op.output_spec()
    name = _Filler(op, settings, _objects(op, source, values)).format(spec["name"], "output.name")
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        raise ArgError("the output name %r is not a file name" % name)
    ext = spec["extension"]
    return name + "." + ext if ext else name


def fill(op, source, output, settings=None, values=None, write_to=None):
    """Fill in every arg for one job.  `output` is the final output path; `write_to` the path the
    tool must write (the temp file; default `output`).  Returns (fields, args, arg_list):
    the format objects, {key: typed value} of the args that are on, and the rendered command line
    pieces.  Raises ArgError."""
    settings = settings if settings is not None else resolve(op)
    objects = _objects(op, source, values)
    objects["output"] = dict(path_fields(output), fullpath=write_to or output)
    filler = _Filler(op, settings, objects)
    typed, argv = {}, []
    for arg in arg_defs(op):
        key = arg["key"]
        rendered = filler.arg_value(key)
        if not settings[key]["on"]:
            continue
        if arg["type"] == "arg":
            typed[key] = True
            argv.append(arg["flag"])
            continue
        typed[key] = rendered if arg["type"] == "text" else settings[key]["value"]
        argv += [rendered] if arg["flag"] == "" else [arg["flag"], rendered]
    return objects, typed, argv


# ---- out of date --------------------------------------------------------------------------
def fingerprint(op, settings=None):
    """A hash of the whole definition (op.definition()) and the arg values: a past run whose
    fingerprint differs from the current one is out of date."""
    settings = resolve(op, settings)
    data = {"definition": op.definition(), "args": settings}
    blob = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---- the user's values: <user data>/op_args.json -----------------------------------------
def store_path():
    from .folders import user_data_dir
    return user_data_dir() / STORE_NAME


def _read_store(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load(op, path=None):
    """The user's values for `op`, resolved: stored values that no longer fit are ignored."""
    stored = _read_store(path or store_path()).get(op.id)
    return resolve(op, stored if isinstance(stored, dict) else None)


def save(op, settings, path=None):
    """Store the user's values for `op` (only what differs from the definition)."""
    path = path or store_path()
    data = _read_store(path)
    form = stored_form(op, resolve(op, settings))
    if form:
        data[op.id] = form
    else:
        data.pop(op.id, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)
