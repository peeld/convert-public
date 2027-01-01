"""Extract FBX metadata: foo.fbx -> foo.fbx.meta (JSON; axes, units, counts, timecode, takes).

Same naming as the media `.meta` files: the full input name plus ".meta", beside the
source.  The work is done by convert/media/fbx.py (ufbx); its docstring describes the file.
The tool is py_ufbx, built in: the ufbx library ships with the app, and an older build
without it marks the row invalid with a message instead of failing.
"""
from convert import Op, OpError, register
from convert.media import fbx


@register
class FbxMeta(Op):
    id = "fbx.meta"
    label = "Extract FBX metadata (.meta JSON)"
    group = "Info"
    kind = "python"
    tool = "py_ufbx"
    inputs = ("fbx",)
    output = {"name": "{input.basename}", "extension": "meta"}     # a.fbx -> a.fbx.meta

    def unavailable(self):
        return fbx.unavailable()

    def run(self, spec, cancel, on_process=None, **args):
        try:
            fbx.extract(spec.input, spec.output)
        except fbx.FbxError as exc:
            raise OpError(str(exc))
