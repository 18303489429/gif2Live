"""Add the QuickTime timed metadata track iOS uses to locate the Live Photo still frame.

Apple Live Photos need three pieces of metadata to be recognized by iOS Photos:

1. A shared asset identifier (UUID) written in the image's MakerNote (tag 0x0011)
   and in the movie's ``com.apple.quicktime.content.identifier`` metadata item.
2. A timed metadata track in the movie, whose key is
   ``com.apple.quicktime.still-image-time``, marking the frame of the movie that
   corresponds to the still image.
3. A track reference (``cdsc``) linking the metadata track to the video track.

Writing only (1) is not enough: without (2) and (3) iOS Photos imports the
pair as a plain photo plus a separate video, so apps such as WeChat never see a
Live Photo.

This module adds the missing timed metadata track to an existing QuickTime (.mov)
or MP4 movie in place, using pure Python box manipulation. Media data is not
re-encoded; the new track holds one sample placed in a new ``mdat`` at the end
of the file. The layout mirrors the track written by an iPhone camera (verified
against a native Live Photo sample: handler ``meta``, sample description
``mebx`` with a ``keys`` atom holding three typed keys, a sample with three
metadata items -- the still image time, the 3x3 still image transform and the
reference dimensions -- and an ``elst`` empty edit that places the sample at the
still image time).

Photos rejects the package when the key table or the sample does not match this
layout, so both are reproduced exactly.
"""

from __future__ import annotations

import os
import pathlib
import struct
import time
from collections.abc import Iterator
from typing import NamedTuple

# Key and key space for the still image time timed metadata item
kKeyStillImageTime = "com.apple.quicktime.still-image-time"
kKeyLivePhotoStillImageTransform = "com.apple.quicktime.live-photo-still-image-transform"
kKeyLivePhotoStillImageTransformReferenceDimensions = (
    "com.apple.quicktime.live-photo-still-image-transform-reference-dimensions"
)
kKeySpaceQuickTimeMetadata = "mdta"

# Mac epoch (1904-01-01) offset used by QuickTime timestamps
_MAC_EPOCH_OFFSET = 2082844800

# Timescale of the metadata track: Apple uses the movie timescale, so the track
# header and the edit list share one unit (600 on an iPhone recording).
_METADATA_MEDIA_TIMESCALE = None

# Key table of the still-image-time track as written by the iPhone camera:
# (key index, key name, 'dtyp' data type). The sample references key index 1;
# indexes 2 and 3 describe the still image transform and its reference size.
_KEY_TABLE = (
    (1, kKeyStillImageTime, 0x41),  # int8: 0xFF
    (2, kKeyLivePhotoStillImageTransform, 0x53),  # 9 x float64 matrix
    (3, kKeyLivePhotoStillImageTransformReferenceDimensions, 0x47),  # 2 x float32
)

# Fixed boxes copied from an iPhone-recorded Live Photo metadata track
_GMHD_BOX = bytes.fromhex("00000020676d686400000018676d696e00000000004080008000800000000000")
_DATA_HDLR_BOX = bytes.fromhex(
    "0000003868646c720000000064686c72616c69736170706c0000000000000000"
    "17436f7265204d6564696120446174612048616e646c6572"
)
_DINF_BOX = bytes.fromhex("0000002464696e660000001c6472656600000000000000010000000c616c697300000001")

_IDENTITY_MATRIX = struct.pack(
    ">9I",
    0x00010000, 0, 0,
    0, 0x00010000, 0,
    0, 0, 0x40000000,
)  # fmt: skip

# Container boxes whose payload is a sequence of plain child boxes
_CONTAINER_TYPES = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf"}


class _Box(NamedTuple):
    """A parsed ISO-BMFF / QuickTime box."""

    offset: int  # absolute offset of the box header in the file
    size: int
    type: bytes
    header_size: int

    @property
    def content_offset(self) -> int:
        return self.offset + self.header_size

    @property
    def end(self) -> int:
        return self.offset + self.size


def _iter_boxes(data: bytes | bytearray, start: int, end: int) -> Iterator[_Box]:
    """Yield boxes in ``data[start:end]``."""
    pos = start
    while pos + 8 <= end:
        size, box_type = struct.unpack(">I4s", data[pos : pos + 8])
        header_size = 8
        if size == 1:
            if pos + 16 > end:
                break
            size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
            header_size = 16
        elif size == 0:
            size = end - pos
        if size < header_size or pos + size > end:
            break
        yield _Box(pos, size, box_type, header_size)
        pos += size


def _box(box_type: bytes, payload: bytes) -> bytes:
    """Build a box with an 8-byte header."""
    return struct.pack(">I4s", 8 + len(payload), box_type) + payload


def _full_box(box_type: bytes, payload: bytes) -> bytes:
    """Build a version 0 / flags 0 full box."""
    return _box(box_type, b"\x00\x00\x00\x00" + payload)


def _find_moov(data: bytes | bytearray) -> _Box | None:
    """Return the top-level ``moov`` box, if any."""
    for box in _iter_boxes(data, 0, len(data)):
        if box.type == b"moov":
            return box
    return None


def _find_child(data: bytes | bytearray, parent: _Box, box_type: bytes) -> _Box | None:
    """Return the first child box of ``parent`` with ``box_type``."""
    for box in _iter_boxes(data, parent.content_offset, parent.end):
        if box.type == box_type:
            return box
    return None


def _children(data: bytes | bytearray, parent: _Box) -> list[_Box]:
    return list(_iter_boxes(data, parent.content_offset, parent.end))


def _movie_timescale_and_duration(data: bytes | bytearray, moov: _Box) -> tuple[int, int]:
    """Return (timescale, duration) from the movie header."""
    mvhd = _find_child(data, moov, b"mvhd")
    if mvhd is None:
        raise ValueError("movie has no mvhd box")
    content = mvhd.content_offset
    version = data[content]
    if version == 1:
        timescale = struct.unpack(">I", data[content + 20 : content + 24])[0]
        duration = struct.unpack(">Q", data[content + 24 : content + 32])[0]
    else:
        timescale = struct.unpack(">I", data[content + 12 : content + 16])[0]
        duration = struct.unpack(">I", data[content + 16 : content + 20])[0]
    return timescale, duration


def _track_id(data: bytes | bytearray, trak: _Box) -> int | None:
    tkhd = _find_child(data, trak, b"tkhd")
    if tkhd is None:
        return None
    content = tkhd.content_offset
    version = data[content]
    if version == 1:
        return struct.unpack(">I", data[content + 20 : content + 24])[0]
    return struct.unpack(">I", data[content + 12 : content + 16])[0]


def _track_handler(data: bytes | bytearray, trak: _Box) -> bytes | None:
    mdia = _find_child(data, trak, b"mdia")
    if mdia is None:
        return None
    hdlr = _find_child(data, mdia, b"hdlr")
    if hdlr is None:
        return None
    # hdlr content: version/flags(4), componentType(4), componentSubtype(4)
    return bytes(data[hdlr.content_offset + 8 : hdlr.content_offset + 12])


def _track_time_range(data: bytes | bytearray, trak: _Box) -> tuple[int, int] | None:
    """Return (timescale, duration) from a track's media header."""
    mdia = _find_child(data, trak, b"mdia")
    if mdia is None:
        return None
    mdhd = _find_child(data, mdia, b"mdhd")
    if mdhd is None:
        return None
    content = mdhd.content_offset
    version = data[content]
    if version == 1:
        timescale = struct.unpack(">I", data[content + 20 : content + 24])[0]
        duration = struct.unpack(">Q", data[content + 24 : content + 32])[0]
    else:
        timescale = struct.unpack(">I", data[content + 12 : content + 16])[0]
        duration = struct.unpack(">I", data[content + 16 : content + 20])[0]
    return timescale, duration


def _track_dimensions(data: bytes | bytearray, trak: _Box) -> tuple[int, int] | None:
    """Return (width, height) of a track from its track header."""
    tkhd = _find_child(data, trak, b"tkhd")
    if tkhd is None:
        return None
    content = tkhd.content_offset
    version = data[content]
    if version == 1:
        width, height = struct.unpack(">II", data[content + 88 : content + 96])
    else:
        width, height = struct.unpack(">II", data[content + 76 : content + 84])
    return width >> 16, height >> 16


def _tracks(data: bytes | bytearray, moov: _Box) -> list[_Box]:
    return [box for box in _children(data, moov) if box.type == b"trak"]


def _find_still_image_time_track(data: bytes | bytearray, moov: _Box) -> _Box | None:
    """Return the trak that carries ``com.apple.quicktime.still-image-time``."""
    needle = kKeyStillImageTime.encode()
    for trak in _tracks(data, moov):
        if needle in data[trak.offset : trak.end]:
            return trak
    return None


def _still_track_start_seconds(data: bytes | bytearray, moov: _Box, trak: _Box) -> float | None:
    """Return the movie time at which the still frame sits, in seconds."""
    movie_timescale, _ = _movie_timescale_and_duration(data, moov)
    edts = _find_child(data, trak, b"edts")
    if edts is not None:
        elst = _find_child(data, edts, b"elst")
        if elst is not None:
            content = elst.content_offset
            version = data[content]
            count = struct.unpack(">I", data[content + 4 : content + 8])[0]
            p = content + 8
            elapsed = 0
            for _ in range(count):
                if version == 1:
                    seg_duration = struct.unpack(">Q", data[p : p + 8])[0]
                    media_time = struct.unpack(">q", data[p + 8 : p + 16])[0]
                    p += 20
                else:
                    seg_duration = struct.unpack(">I", data[p : p + 4])[0]
                    media_time = struct.unpack(">i", data[p + 4 : p + 8])[0]
                    p += 12
                if media_time >= 0:
                    mdia = _find_child(data, trak, b"mdia")
                    mdhd = _find_child(data, mdia, b"mdhd") if mdia else None
                    if mdhd is None:
                        return None
                    v = data[mdhd.content_offset]
                    if v == 1:
                        media_timescale = struct.unpack(
                            ">I", data[mdhd.content_offset + 20 : mdhd.content_offset + 24]
                        )[0]
                    else:
                        media_timescale = struct.unpack(
                            ">I", data[mdhd.content_offset + 12 : mdhd.content_offset + 16]
                        )[0]
                    return elapsed / movie_timescale + media_time / media_timescale
                elapsed += seg_duration
    # fall back to the start of the track
    return 0.0


def has_still_image_time_track(video_path: str | os.PathLike) -> bool:
    """Return True if the movie contains a ``still-image-time`` timed metadata track."""
    data = pathlib.Path(video_path).read_bytes()
    moov = _find_moov(data)
    if moov is None:
        return False
    return _find_still_image_time_track(data, moov) is not None


def still_image_time(video_path: str | os.PathLike) -> float | None:
    """Return the still frame time (seconds) of the still-image-time track, or None if absent."""
    data = pathlib.Path(video_path).read_bytes()
    moov = _find_moov(data)
    if moov is None:
        return None
    trak = _find_still_image_time_track(data, moov)
    if trak is None:
        return None
    return _still_track_start_seconds(data, moov, trak)


def _build_keys_box() -> bytes:
    """Return the ``keys`` atom holding the typed key table of the track.

    The table is not a full box: it is a plain sequence of entries, each one
    ``size`` + ``index`` + a ``keyd`` box (namespace + key name) + a ``dtyp``
    box (data type of the value).
    """
    entries = b""
    for index, name, data_type in _KEY_TABLE:
        keyd = _box(b"keyd", kKeySpaceQuickTimeMetadata.encode() + name.encode())
        dtyp = _box(b"dtyp", struct.pack(">II", 0, data_type))
        entries += struct.pack(">II", 8 + len(keyd) + len(dtyp), index) + keyd + dtyp
    return _box(b"keys", entries)


def _build_still_image_time_track(
    *,
    track_id: int,
    video_track_id: int,
    movie_timescale: int,
    still_time: float,
    sample_offset: int,
    use_co64: bool,
    width: int,
    height: int,
) -> bytes:
    """Build the complete ``trak`` box for the still-image-time metadata track."""
    now = int(time.time()) + _MAC_EPOCH_OFFSET

    # The metadata track shares the movie timescale, exactly like the track an
    # iPhone writes, so both the edit list and the media header use one unit.
    edit_duration = max(0, round(still_time * movie_timescale))
    sample_edit_duration = 1
    track_duration = edit_duration + sample_edit_duration

    # tkhd
    tkhd = _box(
        b"tkhd",
        struct.pack(">I", 0x0000000F)  # version 0, flags: enabled, in movie, in preview, in poster
        + struct.pack(">II", now, now)
        + struct.pack(">I", track_id)
        + struct.pack(">I", 0)  # reserved
        + struct.pack(">I", track_duration)
        + b"\x00" * 8  # reserved
        + struct.pack(">HHHH", 0, 0, 0, 0)  # layer, alternate group, volume, reserved
        + _IDENTITY_MATRIX
        + struct.pack(">II", 0, 0),  # width, height
    )

    # edts / elst: an empty edit of ``edit_duration`` places the one-sample
    # segment at the still image time. A zero length empty edit is not written:
    # the sample then simply starts at the beginning of the track.
    if edit_duration > 0:
        elst_entries = (
            struct.pack(">IiI", edit_duration, -1, 0x00010000)
            + struct.pack(">IiI", sample_edit_duration, 0, 0x00010000)
        )
        entry_count = 2
    else:
        elst_entries = struct.pack(">IiI", sample_edit_duration, 0, 0x00010000)
        entry_count = 1
    elst = _full_box(b"elst", struct.pack(">I", entry_count) + elst_entries)
    edts = _box(b"edts", elst)

    # tref: cdsc points to the video track (same as Apple's camera output)
    tref = _box(b"tref", _box(b"cdsc", struct.pack(">I", video_track_id)))

    # mdia
    mdhd = _box(
        b"mdhd",
        struct.pack(
            ">IIIIIHH",
            0,  # version/flags
            now,
            now,
            movie_timescale,
            1,  # duration: one sample of one movie timescale unit
            0x55C4,  # language "und"
            0,
        ),
    )
    hdlr_meta = _box(
        b"hdlr",
        struct.pack(">I4s4s4sII", 0, b"mhlr", b"meta", b"appl", 1, 0) + b"\x13Core Media Metadata",
    )

    # stsd: one 'mebx' sample entry with the key table Apple writes
    keys = _build_keys_box()
    mebx = _box(b"mebx", b"\x00" * 6 + struct.pack(">H", 1) + keys)
    stsd = _full_box(b"stsd", struct.pack(">I", 1) + mebx)

    # stts: one sample, duration 1
    stts = _full_box(b"stts", struct.pack(">III", 1, 1, 1))
    # stsc: one chunk with one sample
    stsc = _full_box(b"stsc", struct.pack(">IIII", 1, 1, 1, 1))
    # stsz: one sample holding the three metadata items
    sample_size = len(_still_image_time_sample(width, height))
    stsz = _full_box(b"stsz", struct.pack(">III", 0, 1, sample_size))
    # stco / co64: offset of the sample in the file
    if use_co64:
        stco = _full_box(b"co64", struct.pack(">IQ", 1, sample_offset))
    else:
        stco = _full_box(b"stco", struct.pack(">II", 1, sample_offset))

    stbl = _box(b"stbl", stsd + stts + stsc + stsz + stco)
    minf = _box(b"minf", _GMHD_BOX + _DATA_HDLR_BOX + _DINF_BOX + stbl)
    mdia = _box(b"mdia", mdhd + hdlr_meta + minf)
    return _box(b"trak", tkhd + edts + tref + mdia)


def _still_image_time_sample(width: int, height: int) -> bytes:
    """Return the mdta sample written by an iPhone: three typed metadata items.

    Item 1 is the still image time (int8 ``0xFF``), item 2 the 3x3 still image
    transform (identity) and item 3 the reference dimensions of the video
    (two float32 values).
    """
    still = struct.pack(">II", 9, 1) + b"\xff"
    matrix = struct.pack(">9d", 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    transform = struct.pack(">II", 8 + len(matrix), 2) + matrix
    dimensions = struct.pack(">2f", float(width), float(height))
    reference = struct.pack(">II", 8 + len(dimensions), 3) + dimensions
    return still + transform + reference


def _stco_box_locations(data: bytes | bytearray, moov: _Box) -> list[_Box]:
    """Return all stco / co64 boxes inside ``moov``."""
    found: list[_Box] = []
    for trak in _tracks(data, moov):
        mdia = _find_child(data, trak, b"mdia")
        if mdia is None:
            continue
        minf = _find_child(data, mdia, b"minf")
        if minf is None:
            continue
        stbl = _find_child(data, minf, b"stbl")
        if stbl is None:
            continue
        for box in _children(data, stbl):
            if box.type in (b"stco", b"co64"):
                found.append(box)
    return found


def _shift_chunk_offsets(moov_bytes: bytearray, boxes: list[tuple[_Box, int]], shift: int) -> None:
    """Add ``shift`` to every chunk offset at or beyond the given threshold.

    Args:
        moov_bytes: mutable moov bytes (relative to the moov's original offset).
        boxes: list of (stco/co64 box, threshold absolute offset).
        shift: number of bytes added to the moov box, which shifts all data after it.
    """
    for box, threshold in boxes:
        content = box.content_offset
        count = struct.unpack(">I", moov_bytes[content + 4 : content + 8])[0]
        if box.type == b"stco":
            for i in range(count):
                pos = content + 8 + i * 4
                value = struct.unpack(">I", moov_bytes[pos : pos + 4])[0]
                if value >= threshold:
                    struct.pack_into(">I", moov_bytes, pos, value + shift)
        else:  # co64
            for i in range(count):
                pos = content + 8 + i * 8
                value = struct.unpack(">Q", moov_bytes[pos : pos + 8])[0]
                if value >= threshold:
                    struct.pack_into(">Q", moov_bytes, pos, value + shift)


def add_still_image_time_track(
    video_path: str | os.PathLike,
    still_time: float | None = None,
    *,
    grow_mdat: bool = True,
) -> bool:
    """Add Apple's ``still-image-time`` timed metadata track to a QuickTime movie.

    The track is appended to the movie without re-encoding any media data. If the
    movie already contains a still-image-time track (for example a video recorded
    on an iPhone), the file is left untouched.

    Args:
        video_path: Path to a QuickTime (.mov) or MP4 movie file. Modified in place.
        still_time: Time in seconds within the movie at which the still image sits.
            Defaults to the middle of the movie.
        grow_mdat: Append the sample to the movie's existing trailing ``mdat``
            instead of writing a second ``mdat`` box, which is what the iPhone
            camera does. Falls back to a new ``mdat`` when the layout does not
            allow it.

    Returns:
        True if the track was added, False if the movie already had one.

    Raises:
        FileNotFoundError: If video_path does not exist.
        ValueError: If the file is not a QuickTime/MP4 movie or has no video track.
    """
    video_path = pathlib.Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"{video_path} does not exist")

    data = video_path.read_bytes()
    moov = _find_moov(data)
    if moov is None:
        raise ValueError(f"{video_path} is not a QuickTime or MP4 movie (no moov box found)")

    # Already has the track: nothing to do
    if _find_still_image_time_track(data, moov) is not None:
        return False

    movie_timescale, movie_duration = _movie_timescale_and_duration(data, moov)
    tracks = _tracks(data, moov)
    track_ids = [tid for trak in tracks if (tid := _track_id(data, trak)) is not None]
    video_track_id = None
    video_duration_seconds = None
    video_size = (0, 0)
    for trak in tracks:
        if _track_handler(data, trak) == b"vide":
            video_track_id = _track_id(data, trak)
            time_range = _track_time_range(data, trak)
            if time_range and time_range[0]:
                video_duration_seconds = time_range[1] / time_range[0]
            video_size = _track_dimensions(data, trak) or (0, 0)
            break
    if video_track_id is None:
        raise ValueError(f"{video_path} has no video track")

    if movie_duration in (0, 0xFFFFFFFF) and video_duration_seconds:
        movie_duration = round(video_duration_seconds * movie_timescale)
    movie_duration_seconds = movie_duration / movie_timescale if movie_timescale else 0.0

    if still_time is None:
        still_time = movie_duration_seconds / 2.0
    still_time = max(0.0, min(float(still_time), movie_duration_seconds))

    new_track_id = max(track_ids, default=0) + 1
    moov_offset = moov.offset
    moov_end = moov.end
    original_size = len(data)

    sample = _still_image_time_sample(*video_size)

    def build(use_co64: bool, sample_offset: int) -> bytes:
        return _build_still_image_time_track(
            track_id=new_track_id,
            video_track_id=video_track_id,
            movie_timescale=movie_timescale,
            still_time=still_time,
            sample_offset=sample_offset,
            use_co64=use_co64,
            width=video_size[0],
            height=video_size[1],
        )

    # Prefer growing the movie's own mdat (as the iPhone camera does) over
    # appending a second mdat box.
    mdats = [box for box in _iter_boxes(data, 0, len(data)) if box.type == b"mdat"]
    last_mdat = mdats[-1] if mdats else None
    layout = "new_mdat"
    if grow_mdat and last_mdat is not None and last_mdat.header_size == 8:
        if last_mdat.end == len(data) and moov.end <= last_mdat.offset:
            layout = "mdat_after_moov"  # moov first, mdat at the end of the file
        elif last_mdat.end == moov.offset:
            layout = "mdat_before_moov"  # mdat directly in front of moov

    def sample_offset_for(delta: int) -> int:
        if layout == "mdat_after_moov":
            return original_size + delta
        if layout == "mdat_before_moov":
            return last_mdat.end
        return original_size + delta + 8

    # First pass to learn the size of the new track, then rebuild it with the real
    # sample offset (the offset value does not change the size of the track).
    new_trak = build(use_co64=False, sample_offset=0)
    delta = len(new_trak)  # bytes added to the moov box
    sample_offset = sample_offset_for(delta)
    use_co64 = sample_offset > 0xFFFFFFFF
    if use_co64:
        new_trak = build(use_co64=True, sample_offset=0)
        delta = len(new_trak)
        sample_offset = sample_offset_for(delta)
    new_trak = build(use_co64=use_co64, sample_offset=sample_offset)

    # Copy the original moov, patch its box size and any chunk offsets that shift
    moov_bytes = bytearray(data[moov_offset:moov_end])
    original_header_size = moov.header_size
    if original_header_size == 8:
        struct.pack_into(">I", moov_bytes, 0, moov.size + delta)
    else:  # 64-bit header
        struct.pack_into(">Q", moov_bytes, 8, moov.size + delta)

    # The stco boxes are located in the original file; translate to offsets relative to moov_bytes
    stco_entries: list[tuple[_Box, int]] = []
    for box in _stco_box_locations(data, moov):
        relative_box = _Box(
            box.offset - moov_offset,
            box.size,
            box.type,
            box.header_size,
        )
        stco_entries.append((relative_box, moov_end))
    # When the sample grows the movie's own mdat in front of moov, everything
    # behind moov moves by the sample size as well.
    shift = len(sample) + delta if layout == "mdat_before_moov" else delta
    _shift_chunk_offsets(moov_bytes, stco_entries, shift)
    moov_bytes.extend(new_trak)

    if layout == "mdat_after_moov":
        # the sample extends the movie's own mdat at the end of the file
        tail = bytearray(data[moov_end:])
        struct.pack_into(">I", tail, last_mdat.offset - moov_end, last_mdat.size + len(sample))
        new_data = data[:moov_offset] + bytes(moov_bytes) + bytes(tail) + sample
    elif layout == "mdat_before_moov":
        # the sample extends the movie's own mdat in front of moov
        head = bytearray(data[: last_mdat.end])
        struct.pack_into(">I", head, last_mdat.offset, last_mdat.size + len(sample))
        new_data = (
            bytes(head) + sample + data[last_mdat.end : moov_offset] + bytes(moov_bytes) + data[moov_end:]
        )
    else:
        # new mdat holding the still-image-time sample appended at end of file
        new_data = data[:moov_offset] + bytes(moov_bytes) + data[moov_end:] + _box(b"mdat", sample)

    # Write atomically
    tmp_path = video_path.with_name(f".{video_path.name}.gif2live.tmp")
    try:
        tmp_path.write_bytes(new_data)
        os.replace(tmp_path, video_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return True