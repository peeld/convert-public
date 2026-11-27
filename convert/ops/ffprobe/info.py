"""Extract metadata: foo.mov -> foo.mov.meta (JSON; resolution, codecs, frame count, timecode...).

The output keeps the full input name and adds ".meta", so it never collides with a
converted copy (foo.mp4) and sits next to the source it describes.  The work is done by
convert/media/probe.py (ffprobe); its docstring describes the file's layout.
"""
from convert import Op, OpError, register
from convert.media import probe


@register
class MediaMeta(Op):
    id = "media.meta"
    label = "Extract metadata (.meta JSON)"
    group = "Info"
    kind = "python"
    tool = "ffprobe"
    inputs = ()                  # any file: ffprobe decides whether it is media
    output = {"name": "{input.basename}", "extension": "meta"}     # a.mov -> a.mov.meta

    def run(self, spec, cancel, on_process=None, **args):
        try:
            probe.extract(spec.tool_path, spec.input, spec.output, cancel, on_process)
        except probe.ProbeError as exc:
            raise OpError(str(exc))
