"""Tests for the gif2live pipeline (GIF/video → Live Photo)."""

import pathlib
import subprocess
import sys

import pytest
from PIL import Image

from gif2live.convert import (
    Gif2LiveError,
    check_live_photo,
    find_ffmpeg,
    gif_to_live_photo,
    probe_source,
)
from gif2live.still_image_time import has_still_image_time_track, still_image_time


def make_gif(path: pathlib.Path, frames: int = 30, fps: int = 10, size: int = 64) -> pathlib.Path:
    """Write a small animated GIF for testing."""
    images = []
    for index in range(frames):
        image = Image.new("RGB", (size, size), (index * 4 % 256, 80, 160))
        images.append(image)
    images[0].save(
        path,
        save_all=True,
        append_images=images[1:],
        duration=1000 // fps,
        loop=0,
    )
    return path


@pytest.fixture(scope="module")
def gif(tmp_path_factory) -> pathlib.Path:
    return make_gif(tmp_path_factory.mktemp("src") / "anim.gif")


def test_find_ffmpeg():
    assert pathlib.Path(find_ffmpeg()).exists()


def test_probe_source(gif):
    info = probe_source(gif)
    assert info.width == 64 and info.height == 64
    assert info.frames == 30
    assert info.duration == pytest.approx(3.0, abs=0.1)
    assert info.fps == pytest.approx(10, abs=0.5)
    assert info.frame_times is not None and len(info.frame_times) == 30


def test_probe_source_missing_file(tmp_path):
    with pytest.raises(Gif2LiveError):
        probe_source(tmp_path / "nope.gif")


def test_gif_to_live_photo_default(gif, tmp_path):
    result = gif_to_live_photo(gif, tmp_path)
    assert pathlib.Path(result.image_path).suffix == ".jpg"
    assert pathlib.Path(result.video_path).suffix == ".mov"
    assert result.image_path.rsplit(".", 1)[0] == result.video_path.rsplit(".", 1)[0]
    assert result.still_time == pytest.approx(0.0, abs=0.05)
    assert result.duration == pytest.approx(3.0, abs=0.1)

    report = check_live_photo(result.image_path, result.video_path)
    assert report["is_live_photo"]
    assert report["asset_id"] == result.asset_id
    assert report["has_still_image_time_track"]
    assert not report["issues"]


def test_gif_to_live_photo_middle_frame(gif, tmp_path):
    result = gif_to_live_photo(gif, tmp_path, still_frame=15)
    assert result.still_time == pytest.approx(1.5, abs=0.05)
    assert still_image_time(result.video_path) == pytest.approx(1.5, abs=0.05)


def test_gif_to_live_photo_still_time(gif, tmp_path):
    result = gif_to_live_photo(gif, tmp_path, still_time=2.0)
    # the source is exactly as long as the clip, so the clip cannot start earlier
    assert result.still_time == pytest.approx(2.0, abs=0.1)
    assert has_still_image_time_track(result.video_path)


def test_gif_to_live_photo_centers_clip_on_still_time(tmp_path):
    source = make_gif(tmp_path / "long.gif", frames=60)  # 6 s
    result = gif_to_live_photo(source, tmp_path / "out", still_time=3.0)
    assert result.still_time == pytest.approx(1.5, abs=0.1)  # clip starts at 1.5 s


def test_gif_to_live_photo_trims_long_source(tmp_path):
    source = make_gif(tmp_path / "long.gif", frames=60)  # 6 s
    result = gif_to_live_photo(source, tmp_path / "out")
    assert result.duration == pytest.approx(3.0, abs=0.1)
    assert any("trimmed" in warning for warning in result.warnings)


def test_gif_to_live_photo_pvt(gif, tmp_path):
    result = gif_to_live_photo(gif, tmp_path, pvt=True)
    assert result.pvt_path is not None
    pvt = pathlib.Path(result.pvt_path)
    assert pvt.suffix == ".pvt" and pvt.is_dir()
    assert (pvt / "metadata.plist").exists()
    # the package must hold byte-identical copies: rewriting the movie header would
    # drop the empty edit that positions the still-image-time sample
    image, video = pathlib.Path(result.image_path), pathlib.Path(result.video_path)
    assert (pvt / image.name).read_bytes() == image.read_bytes()
    assert (pvt / video.name).read_bytes() == video.read_bytes()
    # the pair next to the .pvt must still share the asset id
    assert check_live_photo(result.image_path, result.video_path)["asset_id"] == result.asset_id


def test_gif_to_live_photo_heic_hevc(gif, tmp_path):
    result = gif_to_live_photo(gif, tmp_path, image_format="heic", video_codec="hevc")
    assert pathlib.Path(result.image_path).suffix == ".heic"
    assert not result.warnings
    assert check_live_photo(result.image_path, result.video_path)["is_live_photo"]


def test_gif_to_live_photo_out_of_range_frame(gif, tmp_path):
    with pytest.raises(Gif2LiveError):
        gif_to_live_photo(gif, tmp_path, still_frame=999)


def test_gif_to_live_photo_unsupported_file(tmp_path):
    source = tmp_path / "notes.txt"
    source.write_text("not an animation")
    with pytest.raises(Gif2LiveError):
        gif_to_live_photo(source, tmp_path)


def test_gif_to_live_photo_no_overwrite(gif, tmp_path):
    gif_to_live_photo(gif, tmp_path)
    with pytest.raises(Gif2LiveError):
        gif_to_live_photo(gif, tmp_path, overwrite=False)


def test_check_live_photo_reports_plain_video(gif, tmp_path):
    result = gif_to_live_photo(gif, tmp_path)
    other = make_gif(tmp_path / "other.gif", frames=5)
    plain = tmp_path / "plain.mov"
    ffmpeg = find_ffmpeg()
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-i", str(other), "-c:v", "libx264", str(plain)],
        check=True,
    )
    report = check_live_photo(result.image_path, plain)
    assert not report["is_live_photo"]
    assert report["issues"]


def test_cli_json_output(gif, tmp_path):
    process = subprocess.run(
        [sys.executable, "-m", "gif2live", str(gif), "-o", str(tmp_path / "cli"), "--json"],
        capture_output=True,
        text=True,
    )
    assert process.returncode == 0, process.stderr
    assert '"asset_id"' in process.stdout
    assert '"still_time"' in process.stdout
