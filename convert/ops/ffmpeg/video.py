"""Burn In Timecode: the video re-encoded as H.264 with its timecode drawn on each frame,
its audio copied, and a timecode track from the same start (<stem>.tc.mov).

It uses the start timecode and rates the app knows (JobSpec.values: tc_start, tc_rate,
video_rate) and reads any it doesn't from the file with ffprobe.  What it used goes in
JobSpec.details for the app's record of the run.  H.264 is libopenh264 when the ffmpeg
has it (LGPL builds), else libx264.  drawtext gets a font file found here (PEEL_FONT,
else a system monospace font), so it needs no fontconfig.
"""
from convert import Op, OpError, register
from convert.media import ffmpeg, probe, timecode


def start_at(tc, tc_rate, rate):
    """The start timecode to burn in at the video's rate, and warnings: the video's own
    when it counts at that rate; converted when it counts at another; else midnight."""
    if not tc:
        return "00:00:00:00", ["no timecode: burnt in from 00:00:00:00"]
    tc_rate = tc_rate or rate
    if tc_rate == rate:
        return tc, []
    frames = round(timecode.seconds(tc, tc_rate) * rate)
    converted = timecode.frames_tc(frames, rate, timecode.is_drop(tc) and timecode.nominal(rate) in (30, 60))
    return converted, ["timecode %s counts at %s, the video at %s: burnt in from %s" % (tc, tc_rate, rate, converted)]


@register
class BurnInTimecode(Op):
    id = "video.burn-in-timecode"
    label = "Burn In Timecode"
    group = "Video"
    kind = "python"
    tool = "ffmpeg"
    inputs = probe.VIDEO_EXTENSIONS
    output = {"name": "{input.stem}.tc", "extension": "mov"}
    values = ("tc_start", "tc_rate", "video_rate")
    args = [{"key": "bitrate", "type": "text", "default": "20M", "use": "always",
             "label": "Video bitrate (ffmpeg -b:v, e.g. 20M)"}]

    def run(self, spec, cancel, on_process=None, bitrate="20M", **args):
        try:
            values = probe.fill_values(spec.values, spec.input, self.values, cancel, on_process)
        except probe.ProbeError as exc:
            raise OpError(str(exc))
        rate = timecode.parse_rate(values.get("video_rate"))
        if rate is None:
            raise OpError("the video's frame rate isn't known")
        start, warnings = start_at(values.get("tc_start"), timecode.parse_rate(values.get("tc_rate")), rate)
        drawtext = ":".join([
            "drawtext=fontfile=" + ffmpeg.filter_value(ffmpeg.font()),
            "timecode=" + ffmpeg.filter_value(start),
            "rate=" + timecode.rate_text(rate),
            "fontsize=h/16", "fontcolor=white",
            "box=1", "boxcolor=black@0.6", "boxborderw=8",
            "x=(w-tw)/2", "y=h-th-h/24",
        ])
        encoder = ffmpeg.h264_encoder(spec.tool_path)
        extra = ["-allow_skip_frames", "0"] if encoder == "libopenh264" else []
        ffmpeg.run([spec.tool_path, "-hide_banner", "-nostdin", "-y", "-i", spec.input,
                    "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0",
                    "-vf", drawtext + ",format=yuv420p",
                    "-c:v", encoder, "-b:v", bitrate, *extra,
                    "-c:a", "copy", "-timecode", start, "-f", "mov", spec.output], cancel, on_process)
        spec.details.update({"tc_start": start, "rate": timecode.rate_text(rate), "warnings": warnings})
