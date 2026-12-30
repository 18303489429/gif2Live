"""Tests for the pure-Python asset id writers used on Windows and Linux."""

from __future__ import annotations

import pathlib
import struct
import subprocess

import piexif
import pytest
from PIL import Image

from gif2live import asset_id
from gif2live.convert import find_ffmpeg
from gif2live.still_image_time import add_still_image_time_track, has_still_image_time_track

ASSET_ID = "3F2504E0-4F89-11D3-9A0C-0305E82C3301"
OTHER_ID = "11111111-2222-3333-4444-555555555555"


def make_image(path: pathlib.Path) -> pathlib.Path:
    Image.new("RGB", (64, 64), (30, 90, 200)).save(path, "JPEG", quality=95)
    return path


def make_video(path: pathlib.Path, seconds: float = 2.0) -> pathlib.Path:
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


def decodes(path: pathlib.Path) -> bool:
    """Return True if ffmpeg decodes the whole movie, which proves the chunk offsets are valid."""
    result = subprocess.run(
        [find_ffmpeg(), "-v", "error", "-i", str(path), "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0 and not result.stderr.strip()


class TestMakerNote:
    def test_layout_matches_core_graphics(self):
        note = asset_id.build_apple_makernote(ASSET_ID)
        assert note.startswith(b"Apple iOS\x00\x00\x01")
        assert note[12:14] == b"MM"
        assert struct.unpack(">H", note[14:16])[0] == 1  # one entry
        tag, field_type, count, value_offset = struct.unpack(">HHII", note[16:28])
        assert (tag, field_type, count, value_offset) == (0x0011, 2, len(ASSET_ID) + 1, 32)
        assert note[28:32] == b"\x00\x00\x00\x00"
        assert note[32:] == ASSET_ID.encode() + b"\x00"
        assert len(note) == 69

    def test_roundtrip(self):
        assert asset_id.parse_apple_makernote(asset_id.build_apple_makernote(ASSET_ID)) == ASSET_ID

    @pytest.mark.parametrize("value", [None, b"", b"Exif\x00\x00MM\x00\x2a", b"Apple iOS\x00\x00\x01"])
    def test_parse_rejects_foreign_notes(self, value):
        assert asset_id.parse_apple_makernote(value) is None


class TestImage:
    def test_write_and_read(self, tmp_path):
        image = make_image(tmp_path / "clip.jpg")
        assert asset_id.live_id_image_pure(image) is None
        asset_id.add_asset_id_to_image_file_pure(image, ASSET_ID)
        assert asset_id.live_id_image_pure(image) == ASSET_ID

    def test_overwrites_existing_id(self, tmp_path):
        image = make_image(tmp_path / "clip.jpg")
        asset_id.add_asset_id_to_image_file_pure(image, ASSET_ID)
        asset_id.add_asset_id_to_image_file_pure(image, OTHER_ID)
        assert asset_id.live_id_image_pure(image) == OTHER_ID

    def test_preserves_other_exif_tags(self, tmp_path):
        image = make_image(tmp_path / "clip.jpg")
        exif = piexif.load(str(image))
        exif["0th"][piexif.ImageIFD.Make] = b"gif2live"
        exif["Exif"][piexif.ExifIFD.ColorSpace] = 1
        piexif.insert(piexif.dump(exif), str(image))

        asset_id.add_asset_id_to_image_file_pure(image, ASSET_ID)

        after = piexif.load(str(image))
        assert after["0th"][piexif.ImageIFD.Make] == b"gif2live"
        assert after["Exif"][piexif.ExifIFD.ColorSpace] == 1
        assert asset_id.live_id_image_pure(image) == ASSET_ID

    def test_rejects_heic(self, tmp_path):
        path = tmp_path / "clip.heic"
        path.write_bytes(b"not really heic")
        with pytest.raises(ValueError):
            asset_id.add_asset_id_to_image_file_pure(path, ASSET_ID)


class TestVideo:
    def test_creates_metadata_when_absent(self, tmp_path):
        video = make_video(tmp_path / "clip.mov")
        assert asset_id.live_id_video_pure(video) is None
        assert asset_id.add_asset_id_to_video_file_pure(video, ASSET_ID) is None
        assert asset_id.live_id_video_pure(video) == ASSET_ID
        assert decodes(video)

    def test_replaces_existing_id(self, tmp_path):
        video = make_video(tmp_path / "clip.mov")
        asset_id.add_asset_id_to_video_file_pure(video, ASSET_ID)
        asset_id.add_asset_id_to_video_file_pure(video, OTHER_ID)
        assert asset_id.live_id_video_pure(video) == OTHER_ID
        assert decodes(video)

    def test_keeps_still_image_time_track(self, tmp_path):
        video = make_video(tmp_path / "clip.mov")
        add_still_image_time_track(video, still_time=1.0)
        asset_id.add_asset_id_to_video_file_pure(video, ASSET_ID)
        assert has_still_image_time_track(video)
        assert asset_id.live_id_video_pure(video) == ASSET_ID
        assert decodes(video)

    def test_keeps_other_movie_metadata(self, tmp_path):
        raw = make_video(tmp_path / "raw.mov")
        video = tmp_path / "clip.mov"
        subprocess.run(
            [
                find_ffmpeg(),
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(raw),
                "-c",
                "copy",
                "-movflags",
                "use_metadata_tags",
                "-metadata",
                "com.apple.quicktime.make=gif2live",
                str(video),
            ],
            check=True,
        )
        assert b"com.apple.quicktime.make" in video.read_bytes()

        asset_id.add_asset_id_to_video_file_pure(video, ASSET_ID)

        assert asset_id.live_id_video_pure(video) == ASSET_ID
        assert b"com.apple.quicktime.make" in video.read_bytes()
        assert decodes(video)

    def test_reports_error_for_non_movie(self, tmp_path):
        path = tmp_path / "clip.mov"
        path.write_bytes(b"definitely not a movie")
        assert asset_id.add_asset_id_to_video_file_pure(path, ASSET_ID)


class TestPairDispatch:
    def test_macos_frameworks_are_used_by_default(self, monkeypatch):
        from gif2live import pair

        monkeypatch.delenv("GIF2LIVE_PURE_PYTHON", raising=False)
        assert pair._use_pure_python() is (not pair._HAVE_MACOS_FRAMEWORKS)

    def test_make_live_photo_with_pure_python(self, tmp_path, monkeypatch):
        from gif2live import pair

        monkeypatch.setenv("GIF2LIVE_PURE_PYTHON", "1")
        image = make_image(tmp_path / "clip.jpg")
        video = make_video(tmp_path / "clip.mov")

        asset = pair.make_live_photo(image, video, still_time=1.0)

        assert asset_id.live_id_image_pure(image) == asset
        assert asset_id.live_id_video_pure(video) == asset
        assert has_still_image_time_track(video)
        assert pair.is_live_photo_pair(image, video) == asset
        assert decodes(video)
