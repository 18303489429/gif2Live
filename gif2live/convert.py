"""Convert a GIF (or any short video) into an Apple Live Photo pair.

This module wraps the whole pipeline in one call:

1. pick the still frame from the source,
2. encode the motion clip as a QuickTime movie,
3. write the Live Photo metadata (shared asset identifier + ``still-image-time``
   timed metadata track) with :func:`gif2live.pair.make_live_photo`,
4. verify the result.

It is used by the ``gif2live`` command line tool, the MCP server and the
``gif2live`` Skill, so that an AI agent can turn a GIF into a Live Photo with a
single call.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from typing import Any

from .pair import is_live_photo_pair, make_live_photo
from .still_image_time import has_still_image_time_track, still_image_time

# Live Photos are short clips; iOS plays a window around the still frame.
DEFAULT_MAX_DURATION = 3.0
DEFAULT_STILL_LEAD = 1.5  # seconds of motion kept before the still frame

ANIMATED_IMAGE_SUFFIXES = {".gif", ".webp", ".apng", ".png"}
VIDEO_SUFFIXES = {".mov", ".mp4", ".m4v", ".webm", ".mkv", ".avi"}

_STILL_FORMATS = {"jpeg", "heic"}
_VIDEO_CODECS = {"h264", "hevc"}


class Gif2LiveError(RuntimeError):
    """Raised when a GIF or video cannot be converted to a Live Photo."""


@dataclass
class SourceInfo:
    """Basic properties of the source animation or video."""

    path: str
    duration: float
    fps: float
    width: int
    height: int
    frames: int | None = None
    frame_times: list[float] | None = None  # start time of each frame (animated images)


@dataclass
class LivePhotoResult:
    """Result of a GIF → Live Photo conversion."""

    image_path: str
    video_path: str
    asset_id: str
    still_time: float
    duration: float
    width: int
    height: int
    fps: float
    image_format: str
    video_codec: str
    source: str
    output_dir: str
    pvt_path: str | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def find_ffmpeg() -> str:
    """Return a usable ffmpeg executable.

    Prefers an ffmpeg on ``PATH`` and falls back to the binary bundled with the
    ``imageio-ffmpeg`` package, so a freshly cloned project works without
    installing ffmpeg through Homebrew.
    """
    env_ffmpeg = os.environ.get("FFMPEG_BINARY")
    if env_ffmpeg and pathlib.Path(env_ffmpeg).exists():
        return env_ffmpeg
    which = shutil.which("ffmpeg")
    if which:
        return which
    try:
        import imageio_ffmpeg
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise Gif2LiveError(
            "ffmpeg not found. Install it with `brew install ffmpeg` or "
            "`uv pip install imageio-ffmpeg`."
        ) from exc
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a command, returning the completed process and raising on failure."""
    process = subprocess.run(cmd, capture_output=True, text=True)
    if process.returncode != 0:
        raise Gif2LiveError(f"command failed ({' '.join(cmd)}):\n{process.stderr.strip()}")
    return process


def probe_source(source: str | os.PathLike) -> SourceInfo:
    """Return duration, frame rate and size of an animated image or video."""
    source = pathlib.Path(source)
    if not source.exists():
        raise Gif2LiveError(f"{source} does not exist")

    if source.suffix.lower() in ANIMATED_IMAGE_SUFFIXES:
        try:
            from PIL import Image
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise Gif2LiveError("Pillow is required to read animated images: `uv pip install pillow`") from exc
        try:
            with Image.open(source) as im:
                frames = getattr(im, "n_frames", 1)
                width, height = im.size
                total_ms = 0.0
                frame_times: list[float] = []
                for index in range(frames):
                    im.seek(index)
                    frame_times.append(total_ms / 1000.0)
                    total_ms += im.info.get("duration", 100)
        except Exception as exc:
            raise Gif2LiveError(f"could not read {source}: {exc}") from exc
        duration = total_ms / 1000.0 if total_ms else 0.0
        fps = frames / duration if duration > 0 else 10.0
        return SourceInfo(str(source), round(duration, 3), round(fps, 3), width, height, frames, frame_times)

    ffmpeg = find_ffmpeg()
    process = subprocess.run([ffmpeg, "-hide_banner", "-i", str(source)], capture_output=True, text=True)
    stderr = process.stderr
    duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if not duration_match:
        raise Gif2LiveError(f"could not determine the duration of {source}")
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    video_match = re.search(r"Stream #\d+:\d+.*Video:.*?(\d{2,5})x(\d{2,5})", stderr)
    if not video_match:
        raise Gif2LiveError(f"{source} has no video stream")
    width, height = int(video_match.group(1)), int(video_match.group(2))
    fps_match = re.search(r"(\d+(?:\.\d+)?)\s*fps", stderr)
    fps = float(fps_match.group(1)) if fps_match else 30.0
    return SourceInfo(str(source), round(duration, 3), round(fps, 3), width, height, None)


def _export_still(source: pathlib.Path, frame_index: int, frame_time: float, dest_png: pathlib.Path) -> None:
    """Export a single frame of the source as a PNG."""
    if source.suffix.lower() in ANIMATED_IMAGE_SUFFIXES:
        from PIL import Image

        with Image.open(source) as im:
            if frame_index >= getattr(im, "n_frames", 1):
                raise Gif2LiveError(
                    f"still frame {frame_index} is out of range ({source.name} has "
                    f"{getattr(im, 'n_frames', 1)} frames)"
                )
            im.seek(frame_index)
            im.convert("RGB").save(dest_png)
        return

    ffmpeg = find_ffmpeg()
    _run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{frame_time:.3f}", "-i", str(source),
        "-frames:v", "1", "-update", "1", str(dest_png),
    ])  # fmt: skip


def _write_still(png_path: pathlib.Path, dest_path: pathlib.Path, image_format: str) -> None:
    """Write the exported PNG frame as JPEG or HEIC."""
    if image_format == "jpeg":
        from PIL import Image

        with Image.open(png_path) as im:
            im.convert("RGB").save(dest_path, "JPEG", quality=95, subsampling=0)
        return

    # HEIC through Core Graphics (macOS only)
    try:
        import Quartz
        from Foundation import NSURL
    except ImportError as error:
        raise Gif2LiveError(
            "HEIC still images need Core Graphics and are only available on macOS; "
            "use image_format='jpeg' on this platform"
        ) from error

    with tempfile.NamedTemporaryFile(suffix=".heic", delete=False) as tmp:
        tmp_path = pathlib.Path(tmp.name)
    try:
        source = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(str(png_path)), None)
        if not source:
            raise Gif2LiveError(f"could not read {png_path}")
        image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
        destination = Quartz.CGImageDestinationCreateWithURL(
            NSURL.fileURLWithPath_(str(tmp_path)), "public.heic", 1, None
        )
        if not destination:
            raise Gif2LiveError("could not create a HEIC destination (requires macOS 10.13.4+)")
        Quartz.CGImageDestinationAddImage(destination, image, None)
        if not Quartz.CGImageDestinationFinalize(destination):
            raise Gif2LiveError("could not write the HEIC still image")
        shutil.move(str(tmp_path), dest_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _encode_video(
    source: pathlib.Path,
    dest_path: pathlib.Path,
    *,
    fps: float,
    start: float,
    duration: float,
    codec: str,
    audio: bool,
) -> None:
    """Encode the motion clip as a QuickTime movie."""
    ffmpeg = find_ffmpeg()
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-t", f"{duration:.3f}", "-i", str(source)]
    if audio:
        cmd += [
            "-f", "lavfi", "-t", f"{duration:.3f}",
            "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
        ]  # fmt: skip

    video_args = ["-vf", f"fps={fps:g},format=yuv420p"]
    if codec == "hevc":
        video_args += ["-c:v", "libx265", "-tag:v", "hvc1", "-preset", "slow", "-crf", "20"]
    else:
        video_args += ["-c:v", "libx264", "-profile:v", "high", "-preset", "slow", "-crf", "16"]
    cmd += video_args

    if audio:
        cmd += ["-c:a", "aac", "-b:a", "128k", "-shortest"]
    else:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", str(dest_path)]
    _run(cmd)


PVT_METADATA = """<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>PFVideoComplementMetadataVersionKey</key>
    <string>1</string>
</dict>
</plist>
"""


def package_pvt(image_path: pathlib.Path, video_path: pathlib.Path, pvt_dir: str | os.PathLike) -> pathlib.Path:
    """Copy an already finished Live Photo pair into a ``.pvt`` package.

    The files are copied verbatim: rewriting them (as ``save_live_photo_pair_as_pvt``
    does when it re-applies the metadata) lets AVFoundation rewrite the movie header,
    which drops the empty edit that positions the ``still-image-time`` sample and
    makes Photos reject the package.
    """
    pvt_dir = pathlib.Path(pvt_dir)
    pvt_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(image_path, pvt_dir / image_path.name)
    shutil.copy(video_path, pvt_dir / video_path.name)
    (pvt_dir / "metadata.plist").write_text(PVT_METADATA, encoding="utf-8")
    return pvt_dir


def gif_to_live_photo(
    source: str | os.PathLike,
    output_dir: str | os.PathLike | None = None,
    *,
    still_frame: int = 0,
    still_time: float | None = None,
    image_format: str = "jpeg",
    video_codec: str = "h264",
    fps: float | None = None,
    duration: float | None = None,
    audio: bool = True,
    pvt: bool = False,
    name: str | None = None,
    overwrite: bool = True,
) -> LivePhotoResult:
    """Convert an animated image or short video into a Live Photo pair.

    Args:
        source: Path to a GIF/WebP/APNG animation or a video file.
        output_dir: Directory for the output files; defaults to ``<source stem>_live``
            next to the source.
        still_frame: Index of the frame used as the still image (animated images only).
        still_time: Time in seconds, inside the source, of the frame used as the still image.
            When omitted the still frame is the first frame and the
            ``still-image-time`` track points at 0 s; otherwise the clip is trimmed
            around that moment (up to 1.5 s of motion before it).
        image_format: ``jpeg`` (most compatible) or ``heic`` (iPhone default).
        video_codec: ``h264`` (most compatible) or ``hevc`` (iPhone default).
        fps: Frame rate of the output clip; defaults to the source frame rate (max 30).
        duration: Length of the output clip in seconds; defaults to at most 3 s.
        audio: Add a silent AAC track, as iPhone Live Photos always carry audio.
        pvt: Also write a ``.pvt`` package (macOS Photos import).
        name: Base name for the output files; defaults to the source stem.
        overwrite: Replace existing output files.

    Returns:
        A :class:`LivePhotoResult` describing the generated files.

    Raises:
        Gif2LiveError: If the source cannot be read or converted.
    """
    source = pathlib.Path(source).expanduser().resolve()
    if not source.exists():
        raise Gif2LiveError(f"{source} does not exist")
    if source.suffix.lower() not in ANIMATED_IMAGE_SUFFIXES | VIDEO_SUFFIXES:
        raise Gif2LiveError(
            f"{source.name} is not a supported animation or video "
            f"({', '.join(sorted(ANIMATED_IMAGE_SUFFIXES | VIDEO_SUFFIXES))})"
        )
    image_format = image_format.lower().replace("jpg", "jpeg")
    if image_format not in _STILL_FORMATS:
        raise Gif2LiveError(f"image_format must be one of {sorted(_STILL_FORMATS)}")
    video_codec = video_codec.lower()
    if video_codec not in _VIDEO_CODECS:
        raise Gif2LiveError(f"video_codec must be one of {sorted(_VIDEO_CODECS)}")

    info = probe_source(source)
    is_animation = source.suffix.lower() in ANIMATED_IMAGE_SUFFIXES
    out_fps = min(float(fps or info.fps or 30.0), 60.0)
    if out_fps <= 0:
        out_fps = 30.0

    # Work out where the still frame sits inside the source
    if still_time is not None:
        source_still_time = max(0.0, min(float(still_time), max(info.duration, 0.0)))
    elif is_animation:
        if info.frame_times and still_frame < len(info.frame_times):
            source_still_time = info.frame_times[still_frame]
        else:
            source_still_time = still_frame / info.fps if info.fps else 0.0
    else:
        source_still_time = 0.0

    if is_animation:
        if still_time is not None and info.frame_times:
            still_index = min(range(len(info.frame_times)), key=lambda i: abs(info.frame_times[i] - source_still_time))
        else:
            still_index = still_frame
    else:
        still_index = 0

    # Trim the clip around the still frame; Live Photos are short
    source_duration = info.duration if info.duration > 0 else DEFAULT_MAX_DURATION
    clip_duration = float(duration) if duration else min(source_duration, DEFAULT_MAX_DURATION)
    clip_duration = max(0.1, min(clip_duration, source_duration))
    start = max(0.0, min(source_still_time - DEFAULT_STILL_LEAD, max(source_duration - clip_duration, 0.0)))
    still_time_in_clip = max(0.0, min(source_still_time - start, clip_duration))

    warnings: list[str] = []
    if info.duration > DEFAULT_MAX_DURATION + 0.01 and duration is None:
        warnings.append(
            f"source is {info.duration:.2f}s long; trimmed to {clip_duration:.2f}s "
            f"(pass duration= to keep more)"
        )
    if is_animation and still_index >= (info.frames or 1):
        raise Gif2LiveError(f"still_frame {still_index} is out of range ({info.frames} frames)")

    stem = name or source.stem
    out_dir = pathlib.Path(output_dir).expanduser() if output_dir else source.parent / f"{source.stem}_live"
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    image_path = out_dir / f"{stem}{'.heic' if image_format == 'heic' else '.jpg'}"
    video_path = out_dir / f"{stem}.mov"
    for path in (image_path, video_path):
        if path.exists() and not overwrite:
            raise Gif2LiveError(f"{path} already exists (pass overwrite=True to replace it)")

    with tempfile.TemporaryDirectory(prefix="gif2live-") as tmp_dir:
        png_path = pathlib.Path(tmp_dir) / "still.png"
        _export_still(source, still_index, source_still_time, png_path)
        _write_still(png_path, image_path, image_format)
        _encode_video(
            source,
            video_path,
            fps=out_fps,
            start=start,
            duration=clip_duration,
            codec=video_codec,
            audio=audio,
        )

    asset_id = make_live_photo(image_path, video_path, still_time=still_time_in_clip)

    pvt_path: pathlib.Path | None = None
    if pvt:
        pvt_path = package_pvt(image_path, video_path, out_dir / f"{image_path.stem}.pvt")

    # Verify what was written
    if not is_live_photo_pair(image_path, video_path):
        raise Gif2LiveError("the generated pair failed the Live Photo verification")
    if not has_still_image_time_track(video_path):
        raise Gif2LiveError("the generated video is missing the still-image-time track")

    written_still_time = still_image_time(video_path)
    if written_still_time is not None and abs(written_still_time - still_time_in_clip) > 0.05:
        warnings.append(
            f"still-image-time track reports {written_still_time:.3f}s, expected {still_time_in_clip:.3f}s"
        )
    if image_format == "jpeg" or video_codec == "h264":
        warnings.append(
            "output uses JPEG/H.264 (Most Compatible). Pass image_format='heic', "
            "video_codec='hevc' for the iPhone default format."
        )

    return LivePhotoResult(
        image_path=str(image_path),
        video_path=str(video_path),
        asset_id=asset_id,
        still_time=round(still_time_in_clip, 3),
        duration=round(clip_duration, 3),
        width=info.width,
        height=info.height,
        fps=round(out_fps, 3),
        image_format=image_format,
        video_codec=video_codec,
        source=str(source),
        output_dir=str(out_dir),
        pvt_path=str(pvt_path) if pvt_path else None,
        warnings=warnings,
    )


def check_live_photo(image_path: str | os.PathLike, video_path: str | os.PathLike) -> dict[str, Any]:
    """Return a report describing whether a photo + video pair is a valid Live Photo."""
    image_path = pathlib.Path(image_path).expanduser()
    video_path = pathlib.Path(video_path).expanduser()
    report: dict[str, Any] = {
        "image_path": str(image_path),
        "video_path": str(video_path),
        "is_live_photo": False,
        "asset_id": None,
        "has_still_image_time_track": False,
        "still_time": None,
        "issues": [],
    }
    pair_id = is_live_photo_pair(image_path, video_path)
    report["is_live_photo"] = bool(pair_id)
    if not pair_id:
        report["issues"].append("the image and video do not share an asset identifier")
        return report
    report["asset_id"] = pair_id if isinstance(pair_id, str) else None
    report["has_still_image_time_track"] = has_still_image_time_track(video_path)
    report["still_time"] = still_image_time(video_path)
    if not report["has_still_image_time_track"]:
        report["issues"].append(
            "the video is missing the still-image-time metadata track; iOS will not show it as a Live Photo"
        )
    return report


def main(argv: list[str] | None = None) -> int:
    """Command line entry point for ``gif2live``."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="gif2live",
        description="Convert a GIF (or short video) into an Apple Live Photo pair.",
    )
    parser.add_argument("source", help="GIF/WebP/APNG animation or video file")
    parser.add_argument("-o", "--output-dir", help="output directory (default: <source>_live)")
    parser.add_argument("--name", help="base name for the output files (default: source stem)")
    parser.add_argument("--still-frame", type=int, default=0, help="frame used as the still image (default: 0)")
    parser.add_argument("--still-time", type=float, help="time in seconds, inside the source, of the still frame")
    parser.add_argument("--format", dest="image_format", choices=sorted(_STILL_FORMATS), default="jpeg", help="still image format")
    parser.add_argument("--codec", dest="video_codec", choices=sorted(_VIDEO_CODECS), default="h264", help="video codec")
    parser.add_argument("--fps", type=float, help="output frame rate (default: source frame rate)")
    parser.add_argument("--duration", type=float, help="clip length in seconds (default: up to 3)")
    parser.add_argument("--no-audio", action="store_true", help="do not add a silent audio track")
    parser.add_argument("--pvt", action="store_true", help="also write a .pvt package for macOS Photos")
    parser.add_argument("--no-overwrite", action="store_true", help="fail if the output files already exist")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)

    try:
        result = gif_to_live_photo(
            args.source,
            args.output_dir,
            still_frame=args.still_frame,
            still_time=args.still_time,
            image_format=args.image_format,
            video_codec=args.video_codec,
            fps=args.fps,
            duration=args.duration,
            audio=not args.no_audio,
            pvt=args.pvt,
            name=args.name,
            overwrite=not args.no_overwrite,
        )
    except (Gif2LiveError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"Live Photo written to {result.output_dir}")
        print(f"  image: {result.image_path}")
        print(f"  video: {result.video_path}")
        print(f"  asset id: {result.asset_id}")
        print(f"  still time: {result.still_time}s of {result.duration}s ({result.width}x{result.height} @ {result.fps:g}fps)")
        if result.pvt_path:
            print(f"  pvt: {result.pvt_path}")
        for warning in result.warnings:
            print(f"  note: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
