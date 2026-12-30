"""Tests for the still-image-time timed metadata track (still_image_time.py)."""

from __future__ import annotations

import pathlib
import struct
import subprocess

import pytest
from click.testing import CliRunner
from PIL import Image

from gif2live import (
    add_still_image_time_track,
    has_still_image_time_track,
    is_live_photo_pair,
    make_live_photo,
    still_image_time,
)
from gif2live.convert import find_ffmpeg
from gif2live.pair import add_asset_id_to_image_file, add_asset_id_to_quicktime_file
from gif2live.pair_cli import main

VIDEO_SECONDS = 3.0


def make_video(path: pathlib.Path, seconds: float = VIDEO_SECONDS) -> pathlib.Path:
    """Generate a short test movie with ffmpeg, so no fixtures are needed."""
    subprocess.run(
        [
            find_ffmpeg(),
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=64x64:rate=10:duration={seconds}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    return path


def make_image(path: pathlib.Path) -> pathlib.Path:
    Image.new("RGB", (64, 64), (30, 90, 200)).save(path, "JPEG", quality=95)
    return path


def make_pair(tmp_path: pathlib.Path, video_suffix: str = ".mov") -> tuple[pathlib.Path, pathlib.Path]:
    """Create a same-stem photo + movie pair."""
    image = make_image(tmp_path / "clip.jpg")
    video = make_video(tmp_path / f"clip{video_suffix}")
    return image, video


def _boxes(data: bytes, start: int, end: int):
    """Yield (type, start, end, header size) of the boxes in ``data[start:end]``."""
    pos = start
    while pos + 8 <= end:
        size, box_type = struct.unpack(">I4s", data[pos : pos + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            break
        yield box_type.decode("latin1"), pos, pos + size, header
        pos += size


def _find(data: bytes, path: list[str], start: int, end: int):
    """Return the first box matching ``path`` inside ``data[start:end]``."""
    for box_type, box_start, box_end, header in _boxes(data, start, end):
        if box_type == path[0]:
            if len(path) == 1:
                return box_start, box_end, header
            found = _find(data, path[1:], box_start + header, box_end)
            if found:
                return found
    return None


def read_still_image_time_sample(video: pathlib.Path) -> list[tuple[int, bytes]]:
    """Return the ``(key index, value)`` items of the still-image-time sample.

    The sample is read through the track's own ``stsz``/``stco`` boxes, the way a
    player does, so a wrong chunk offset is caught here.
    """
    data = video.read_bytes()
    moov = _find(data, ["moov"], 0, len(data))
    for box_type, start, end, header in _boxes(data, moov[0] + moov[2], moov[1]):
        if box_type != "trak" or b"still-image-time" not in data[start:end]:
            continue
        stsz = _find(data, ["mdia", "minf", "stbl", "stsz"], start + header, end)
        sample_size, count = struct.unpack(">II", data[stsz[0] + stsz[2] + 4 : stsz[0] + stsz[2] + 12])
        sizes = (
            [sample_size] * count
            if sample_size
            else [
                struct.unpack(">I", data[stsz[0] + stsz[2] + 12 + i * 4 : stsz[0] + stsz[2] + 16 + i * 4])[0]
                for i in range(count)
            ]
        )
        stco = _find(data, ["mdia", "minf", "stbl", "stco"], start + header, end)
        offset = struct.unpack(">I", data[stco[0] + stco[2] + 8 : stco[0] + stco[2] + 12])[0]
        sample = data[offset : offset + sizes[0]]
        items = []
        pos = 0
        while pos + 8 <= len(sample):
            item_size, key = struct.unpack(">II", sample[pos : pos + 8])
            items.append((key, sample[pos + 8 : pos + item_size]))
            pos += item_size
        return items
    raise AssertionError("the movie has no still-image-time track")


def test_add_still_image_time_track(tmp_path):
    """The track is added, places the still at the requested time and is idempotent."""
    _, video = make_pair(tmp_path)
    assert not has_still_image_time_track(video)

    assert add_still_image_time_track(video, still_time=1.0) is True
    assert has_still_image_time_track(video)
    assert still_image_time(video) == pytest.approx(1.0, abs=0.01)

    size = video.stat().st_size
    assert add_still_image_time_track(video, still_time=2.0) is False
    assert video.stat().st_size == size
    assert still_image_time(video) == pytest.approx(1.0, abs=0.01)
    assert video.read_bytes().count(b"com.apple.quicktime.still-image-time") == 1


def test_still_image_time_sample_is_readable(tmp_path):
    """The track's chunk offset must point at a readable sample with three items.

    Photos rejects the whole pair when the sample cannot be read, so the sample is
    read back through ``stsz``/``stco`` instead of searching the file for it.
    """
    _, video = make_pair(tmp_path)
    add_still_image_time_track(video, still_time=1.0)

    items = read_still_image_time_sample(video)
    assert [key for key, _ in items] == [1, 2, 3]
    assert items[0][1] == b"\xff"
    assert struct.unpack(">9d", items[1][1]) == (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    assert struct.unpack(">2f", items[2][1]) == (64.0, 64.0)


def test_add_still_image_time_track_default_is_middle(tmp_path):
    """Without still_time the still frame is placed in the middle of the movie."""
    _, video = make_pair(tmp_path)
    add_still_image_time_track(video)
    assert still_image_time(video) == pytest.approx(VIDEO_SECONDS / 2, abs=0.05)


def test_make_live_photo_adds_still_image_time_track(tmp_path):
    """make_live_photo() adds the still-image-time track alongside the content identifier."""
    image, video = make_pair(tmp_path)
    make_live_photo(image, video, still_time=1.25)
    assert is_live_photo_pair(image, video)
    assert has_still_image_time_track(video)
    assert still_image_time(video) == pytest.approx(1.25, abs=0.01)


def test_make_live_photo_adds_still_image_time_track_mp4(tmp_path):
    """The track is also added for MP4 sources."""
    image, video = make_pair(tmp_path, ".mp4")
    make_live_photo(image, video)
    assert has_still_image_time_track(video)


def test_cli_still_time(tmp_path):
    """gif2live-pair --still-time sets the still frame time."""
    image, video = make_pair(tmp_path)
    runner = CliRunner()
    result = runner.invoke(main, ["--still-time", "0.5", "--manual", str(image), str(video)])
    assert result.exit_code == 0
    assert has_still_image_time_track(video)
    assert still_image_time(video) == pytest.approx(0.5, abs=0.01)


def test_cli_check_warns_missing_still_track(tmp_path):
    """--check warns when a pair has content identifiers but no still-image-time track."""
    image, video = make_pair(tmp_path)
    add_asset_id_to_image_file(image, "11111111-2222-3333-4444-555555555555")
    add_asset_id_to_quicktime_file(video, "11111111-2222-3333-4444-555555555555")
    runner = CliRunner()
    result = runner.invoke(main, ["--check", "--manual", str(image), str(video)])
    assert result.exit_code == 0
    assert "are Live Photos" in result.output
    assert "missing the still-image-time metadata track" in result.output
