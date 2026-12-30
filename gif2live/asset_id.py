"""Pure-Python writers for the Live Photo asset identifier (content identifier).

An iPhone pairs a photo and a movie into a Live Photo by giving both the same
asset identifier:

* the image carries it in an Apple MakerNote (tag ``0x0011``, shown as ``"17"``
  by exiftool) inside the EXIF Exif IFD;
* the movie carries it in the QuickTime ``mdta`` metadata item
  ``com.apple.quicktime.content.identifier``.

On macOS the project writes both with Core Graphics (cgmetadata) and
AVFoundation. This module writes the same bytes using nothing but the standard
library (plus piexif for JPEG EXIF), so the project also runs on Windows and
Linux where those frameworks do not exist.

The MakerNote built here is byte-identical to the one Core Graphics writes, and
the ``moov/meta`` layout mirrors what AVFoundation produces:

    meta                     (plain box, not a full box)
      hdlr                   handler type ``mdta``
      keys                   key table, namespace ``mdta``
      ilst                   one item per key, box type = key index
        data                 type 1 (UTF-8), locale 0, the value

Only the asset identifier is touched; every other key, item and EXIF tag in the
file is preserved.
"""

from __future__ import annotations

import os
import pathlib
import struct

from .still_image_time import (
    _Box,
    _box,
    _children,
    _find_child,
    _find_moov,
    _full_box,
    _iter_boxes,
)

# Key and key space of the movie-level asset identifier
kKeyContentIdentifier = "com.apple.quicktime.content.identifier"
kKeySpaceQuickTimeMetadata = "mdta"

# Apple MakerNote: "Apple iOS\0" + 0x00 0x01, then a big-endian table of
# 12-byte entries (tag, type, count, value offset) and the values behind it.
_MAKER_NOTE_HEADER = b"Apple iOS\x00\x00\x01"
_MAKER_NOTE_ASSET_ID_TAG = 0x0011
_MAKER_NOTE_VALUE_OFFSET = 32  # header (12) + byte order (2) + count (2) + entry (12) + next (4)

# The hdlr box of an ``mdta`` metadata container, identical in every movie
# written by AVFoundation and by the iPhone camera.
_MDTA_HDLR_BOX = bytes.fromhex(
    "0000002268646c72"  # size 34, 'hdlr'
    "00000000"  # version / flags
    "00000000"  # pre_defined
    "6d647461"  # handler type 'mdta'
    "000000000000000000000000"  # reserved
    "0000"  # empty name
)

# Data type of a UTF-8 ``data`` box and its locale
_DATA_TYPE_UTF8 = 1
_DATA_LOCALE = 0


### Image: Apple MakerNote in the EXIF Exif IFD ###


def build_apple_makernote(asset_id: str) -> bytes:
    """Return the Apple MakerNote holding ``asset_id``.

    The result is byte-identical to the MakerNote Core Graphics writes for the
    same asset id.
    """
    value = asset_id.encode("ascii") + b"\x00"
    return (
        _MAKER_NOTE_HEADER
        + b"MM"
        + struct.pack(">H", 1)  # one entry
        + struct.pack(
            ">HHII",
            _MAKER_NOTE_ASSET_ID_TAG,
            2,  # ASCII
            len(value),
            _MAKER_NOTE_VALUE_OFFSET,
        )
        + struct.pack(">I", 0)  # no next table
        + value
    )


def parse_apple_makernote(maker_note: bytes | None) -> str | None:
    """Return the asset id stored in an Apple MakerNote, or None."""
    if not maker_note or not maker_note.startswith(b"Apple iOS\x00"):
        return None
    if len(maker_note) < _MAKER_NOTE_VALUE_OFFSET or maker_note[12:14] != b"MM":
        return None
    entry_count = struct.unpack(">H", maker_note[14:16])[0]
    pos = 16
    for _ in range(entry_count):
        if pos + 12 > len(maker_note):
            break
        tag, _field_type, value_count, value_offset = struct.unpack(">HHII", maker_note[pos : pos + 12])
        pos += 12
        if tag == _MAKER_NOTE_ASSET_ID_TAG:
            raw = maker_note[value_offset : value_offset + value_count]
            return raw.split(b"\x00", 1)[0].decode("ascii", "replace") or None
    return None


def add_asset_id_to_image_file_pure(image_path: str | os.PathLike, asset_id: str) -> None:
    """Write ``asset_id`` into the MakerNote of a JPEG file, in place.

    The image data is not re-encoded; only the EXIF segment is rewritten and
    every other EXIF tag is preserved.

    Raises:
        FileNotFoundError: If image_path does not exist.
        ValueError: If the file is not a JPEG (HEIC needs Core Graphics).
    """
    import piexif

    path = pathlib.Path(image_path)
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist")
    if path.suffix.lower() not in (".jpg", ".jpeg"):
        raise ValueError(f"{path} is not a JPEG image; only JPEG can be written without Core Graphics")

    exif = piexif.load(str(path))
    exif.setdefault("Exif", {})
    exif["Exif"][piexif.ExifIFD.MakerNote] = build_apple_makernote(asset_id)
    piexif.insert(piexif.dump(exif), str(path))


def live_id_image_pure(image_path: str | os.PathLike) -> str | None:
    """Return the asset id stored in a JPEG file, or None."""
    from PIL import Image

    path = pathlib.Path(image_path)
    with Image.open(path) as image:
        maker_note = image.getexif().get_ifd(0x8769).get(0x927C)
    return parse_apple_makernote(maker_note)


### Movie: mdta metadata item in moov/meta ###


def _meta_children(data: bytes | bytearray, meta: _Box) -> tuple[list[_Box], bool]:
    """Return (child boxes of ``meta``, whether it is a full box).

    QuickTime writes ``moov/meta`` as a plain box; ISO-BMFF (``.mp4``) writes it
    as a full box with four extra version/flags bytes.
    """
    children = list(_iter_boxes(data, meta.content_offset, meta.end))
    if children and children[0].type == b"hdlr":
        return children, False
    children = list(_iter_boxes(data, meta.content_offset + 4, meta.end))
    if children and children[0].type == b"hdlr":
        return children, True
    return [], False


def _parse_keys(data: bytes | bytearray, keys: _Box) -> list[str]:
    """Return the key names of an ``mdta`` key table."""
    content = keys.content_offset
    count = struct.unpack(">I", data[content + 4 : content + 8])[0]
    pos = content + 8
    names: list[str] = []
    for _ in range(count):
        if pos + 8 > keys.end:
            break
        size = struct.unpack(">I", data[pos : pos + 4])[0]
        if size < 8 or pos + size > keys.end:
            break
        namespace = data[pos + 4 : pos + 8]
        value = data[pos + 8 : pos + size]
        names.append(value.decode("utf-8", "replace") if namespace == kKeySpaceQuickTimeMetadata.encode() else "")
        pos += size
    return names


def _parse_ilst(data: bytes | bytearray, ilst: _Box) -> list[tuple[int, int, int, bytes]]:
    """Return the items of an ``mdta`` item list as (key index, type, locale, value)."""
    items: list[tuple[int, int, int, bytes]] = []
    for item in _children(data, ilst):
        key_index = struct.unpack(">I", item.type)[0]
        data_box = _find_child(data, item, b"data")
        if data_box is None:
            continue
        payload = bytes(data[data_box.content_offset : data_box.end])
        if len(payload) < 8:
            continue
        data_type, locale = struct.unpack(">II", payload[:8])
        items.append((key_index, data_type, locale, payload[8:]))
    return items


def _build_meta_box(names: list[str], items: list[tuple[int, int, int, bytes]], full_box: bool) -> bytes:
    """Build the ``moov/meta`` box holding the given keys and items."""
    entries = b""
    for name in names:
        value = name.encode("utf-8")
        entries += struct.pack(">I", 8 + len(value)) + kKeySpaceQuickTimeMetadata.encode() + value
    keys = _full_box(b"keys", struct.pack(">I", len(names)) + entries)

    entries = b""
    for key_index, data_type, locale, value in items:
        data = _box(b"data", struct.pack(">II", data_type, locale) + value)
        entries += struct.pack(">I4s", 8 + len(data), struct.pack(">I", key_index)) + data
    ilst = _box(b"ilst", entries)

    payload = _MDTA_HDLR_BOX + keys + ilst
    return _full_box(b"meta", payload) if full_box else _box(b"meta", payload)


def _shift_chunk_offsets_in_moov(moov_bytes: bytearray, threshold: int, shift: int) -> None:
    """Add ``shift`` to every chunk offset in ``moov_bytes`` at or beyond ``threshold``."""
    root = _Box(0, len(moov_bytes), b"moov", 8)
    for trak in (box for box in _children(moov_bytes, root) if box.type == b"trak"):
        mdia = _find_child(moov_bytes, trak, b"mdia")
        minf = _find_child(moov_bytes, mdia, b"minf") if mdia else None
        stbl = _find_child(moov_bytes, minf, b"stbl") if minf else None
        if stbl is None:
            continue
        for box in _children(moov_bytes, stbl):
            if box.type not in (b"stco", b"co64"):
                continue
            content = box.content_offset
            count = struct.unpack(">I", moov_bytes[content + 4 : content + 8])[0]
            step = 4 if box.type == b"stco" else 8
            fmt = ">I" if box.type == b"stco" else ">Q"
            for i in range(count):
                pos = content + 8 + i * step
                value = struct.unpack(fmt, moov_bytes[pos : pos + step])[0]
                if value >= threshold:
                    struct.pack_into(fmt, moov_bytes, pos, value + shift)


def add_asset_id_to_video_file_pure(video_path: str | os.PathLike, asset_id: str) -> str | None:
    """Write ``asset_id`` as the movie's ``content.identifier``, in place.

    Media data is not re-encoded: only the ``moov`` box is rewritten, and any
    other movie-level metadata is preserved.

    Args:
        video_path: Path to a QuickTime (.mov) or MP4 movie file. Modified in place.
        asset_id: The asset id to write.

    Returns:
        An error message if the movie could not be updated, otherwise None.

    Raises:
        FileNotFoundError: If video_path does not exist.
    """
    path = pathlib.Path(video_path)
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist")

    data = path.read_bytes()
    moov = _find_moov(data)
    if moov is None:
        return f"{path} is not a QuickTime or MP4 movie (no moov box found)"

    names: list[str] = []
    items: list[tuple[int, int, int, bytes]] = []
    full_box = path.suffix.lower() == ".mp4"

    meta = _find_child(data, moov, b"meta")
    if meta is not None:
        children, full_box = _meta_children(data, meta)
        keys_box = next((box for box in children if box.type == b"keys"), None)
        ilst_box = next((box for box in children if box.type == b"ilst"), None)
        if keys_box is not None:
            names = _parse_keys(data, keys_box)
        if ilst_box is not None:
            items = _parse_ilst(data, ilst_box)

    value = asset_id.encode("utf-8")
    if kKeyContentIdentifier in names:
        key_index = names.index(kKeyContentIdentifier) + 1
        replaced = False
        updated: list[tuple[int, int, int, bytes]] = []
        for index, data_type, locale, item_value in items:
            if index == key_index:
                updated.append((index, _DATA_TYPE_UTF8, _DATA_LOCALE, value))
                replaced = True
            else:
                updated.append((index, data_type, locale, item_value))
        if not replaced:
            updated.append((key_index, _DATA_TYPE_UTF8, _DATA_LOCALE, value))
        items = updated
    else:
        names.append(kKeyContentIdentifier)
        items.append((len(names), _DATA_TYPE_UTF8, _DATA_LOCALE, value))

    new_meta = _build_meta_box(names, items, full_box)

    # Rebuild the moov box with the new metadata, keeping the original child order
    parts: list[bytes] = []
    replaced = False
    for child in _children(data, moov):
        if child.type == b"meta" and not replaced:
            parts.append(new_meta)
            replaced = True
        else:
            parts.append(bytes(data[child.offset : child.end]))
    if not replaced:
        parts.append(new_meta)
    payload = b"".join(parts)

    if moov.header_size == 8:
        new_moov = struct.pack(">I4s", 8 + len(payload), b"moov") + payload
    else:
        new_moov = struct.pack(">I4sQ", 1, b"moov", 16 + len(payload)) + payload

    delta = len(new_moov) - moov.size
    if delta:
        moov_bytes = bytearray(new_moov)
        _shift_chunk_offsets_in_moov(moov_bytes, moov.end, delta)
        new_moov = bytes(moov_bytes)

    new_data = data[: moov.offset] + new_moov + data[moov.end :]

    tmp_path = path.with_name(f".{path.name}.gif2live.tmp")
    try:
        tmp_path.write_bytes(new_data)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return None


def live_id_video_pure(video_path: str | os.PathLike) -> str | None:
    """Return the asset id stored in a movie's ``content.identifier``, or None."""
    path = pathlib.Path(video_path)
    data = path.read_bytes()
    moov = _find_moov(data)
    if moov is None:
        return None
    meta = _find_child(data, moov, b"meta")
    if meta is None:
        return None
    children, _full = _meta_children(data, meta)
    keys_box = next((box for box in children if box.type == b"keys"), None)
    ilst_box = next((box for box in children if box.type == b"ilst"), None)
    if keys_box is None or ilst_box is None:
        return None
    names = _parse_keys(data, keys_box)
    if kKeyContentIdentifier not in names:
        return None
    key_index = names.index(kKeyContentIdentifier) + 1
    for index, _data_type, _locale, value in _parse_ilst(data, ilst_box):
        if index == key_index:
            return value.decode("utf-8", "replace") or None
    return None


### Public entry point ###


def live_id_pure(filepath: str | os.PathLike) -> str | None:
    """Return the Live Photo asset id of an image or movie file, or None.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If the file is not a JPEG image or MOV/MP4 movie, or if it is
            a HEIC image (which needs Core Graphics and therefore macOS).
    """
    path = pathlib.Path(filepath)
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist")
    suffix = path.suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        return live_id_image_pure(path)
    if suffix in (".heic", ".heif"):
        raise ValueError(f"{path} is a HEIC image; reading it without Core Graphics is not supported")
    if suffix in (".mov", ".mp4"):
        return live_id_video_pure(path)
    raise ValueError(f"{path} is not a JPEG/HEIC image or MOV/MP4 video file")
