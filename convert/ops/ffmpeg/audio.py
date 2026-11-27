"""Export WAV: the first audio stream as 24-bit PCM Broadcast WAV at its own sample rate
(<stem>.wav).

It uses the start timecode the app knows (JobSpec.values: tc_start, tc_rate) and reads
it from the file with ffprobe when the app didn't pass it.  The bext time reference is
the start timecode as samples since midnight; description and comment say the timecode
as written.  What it used goes in JobSpec.details.
"""
from convert import Op, OpError, app_name, register
from convert.media import ffmpeg, probe, timecode, wav


@register
class ExportWav(Op):
    id = "audio.export-bwf"
    label = "Export WAV (Broadcast WAV with timecode)"
    group = "Audio"
    kind = "python"
    tool = "ffmpeg"
    inputs = probe.VIDEO_EXTENSIONS
    output_ext = "wav"
    output = "{stem}.wav"
    values = ("tc_start", "tc_rate")

    @staticmethod
    def _originator():
        name = app_name()
        return ["-metadata", "encoded_by=" + name, "-metadata", "originator=" + name] if name else []

    def run(self, spec, cancel, on_process=None):
        try:
            values = probe.fill_values(spec.values, spec.input, self.values, cancel, on_process)
        except probe.ProbeError as exc:
            raise OpError(str(exc))
        tc = values.get("tc_start") or ""
        tc_rate = timecode.parse_rate(values.get("tc_rate"))
        timed = bool(tc and tc_rate)
        metadata, warnings = [], []
        if timed:
            timecode.tc_frames(tc, tc_rate)     # that it parses, before ffmpeg runs
            label = "%s@%s" % (tc, timecode.rate_text(tc_rate))
            metadata = ["-metadata", "description=timecode " + label, "-metadata", "comment=timecode " + label]
        else:
            warnings.append("no timecode: the WAV's time reference is 0")
        try:
            ffmpeg.run([spec.tool_path, "-hide_banner", "-nostdin", "-y", "-i", spec.input,
                        "-map", "0:a:0", "-vn", "-c:a", "pcm_s24le", "-write_bext", "1", "-rf64", "auto",
                        *self._originator(), *metadata, "-f", "wav", spec.output], cancel, on_process)
        except OpError as exc:
            if "matches no streams" in str(exc):
                raise OpError("the video has no audio") from None
            raise
        reference, sample_rate = wav.set_time_reference(spec.output, tc, tc_rate) if timed else (0, None)
        spec.details.update({"tc_start": tc, "sample_rate": sample_rate, "time_reference": reference,
                             "warnings": warnings})
