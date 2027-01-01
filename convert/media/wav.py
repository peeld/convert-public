"""Broadcast WAV: find a WAV file's chunks and set its bext time reference.

    set_time_reference(path, tc, tc_rate) -> (time reference, sample rate)

The bext time reference is the start timecode as samples since midnight (frames / the
timecode's exact rate x the sample rate).  Raises convert.OpError with a message for
the user.
"""
import os
import struct

from .. import OpError
from . import timecode


def wav_chunks(fp):
    """{chunk id: (offset of its data, size)} for a RIFF/RF64 WAVE file, up to its data chunk."""
    head = fp.read(12)
    if len(head) < 12 or head[:4] not in (b"RIFF", b"RF64") or head[8:12] != b"WAVE":
        raise OpError("not a WAV file")
    chunks = {}
    while True:
        header = fp.read(8)
        if len(header) < 8:
            return chunks
        cid, size = header[:4], struct.unpack("<I", header[4:])[0]
        chunks[cid] = (fp.tell(), size)
        if cid == b"data":
            return chunks
        fp.seek(size + (size & 1), os.SEEK_CUR)


def set_time_reference(path, tc, tc_rate):
    """Write tc as the bext time reference (samples since midnight at the file's sample
    rate); returns (time reference, sample rate)."""
    with open(path, "r+b") as fp:
        chunks = wav_chunks(fp)
        if b"fmt " not in chunks or b"bext" not in chunks:
            raise OpError("the WAV file has no fmt or bext chunk")
        fp.seek(chunks[b"fmt "][0] + 4)
        sample_rate = struct.unpack("<I", fp.read(4))[0]
        reference = int(timecode.seconds(tc, tc_rate) * sample_rate)
        # bext: Description[256] Originator[32] OriginatorReference[32] Date[10] Time[8], then TimeReference.
        fp.seek(chunks[b"bext"][0] + 338)
        fp.write(struct.pack("<II", reference & 0xFFFFFFFF, reference >> 32))
    return reference, sample_rate
