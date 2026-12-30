"""MCP server that turns GIFs into Apple Live Photos.

The server speaks the Model Context Protocol over stdio, so any MCP client
(Claude Code, Claude Desktop, Cursor, ...) can expose it as tools. Run it with
``gif2live-mcp`` or ``python -m gif2live.mcp_server``.

Note: Doubao Work only accepts remote HTTPS MCP endpoints, so it cannot attach
to this stdio server directly; use the bundled ``gif2live`` Skill there instead.
"""

from __future__ import annotations

import sys
from typing import Any

INSTRUCTIONS = """\
Tools for turning GIF animations (or short videos) into Apple Live Photos.

A Live Photo is a still image plus a short QuickTime movie that share one asset
identifier. `gif_to_live_photo` writes both files, links them and adds the
`still-image-time` metadata track that iOS requires. Use `probe_source` first
when you need the duration or frame count to choose parameters, and
`check_live_photo` to verify files that already exist.
"""


def build_server() -> Any:
    """Create the MCP server with the Live Photo tools registered."""
    try:  # mcp >= 2 renamed FastMCP to MCPServer
        from mcp.server.mcpserver import MCPServer
    except ImportError:  # pragma: no cover - depends on the installed mcp version
        try:
            from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]
        except ImportError as exc:
            raise SystemExit(
                "the MCP SDK is not installed. Run `uv pip install 'mcp>=1.2'` "
                "(or `pip install 'mcp>=1.2'`) inside the gif2live environment."
            ) from exc

    from .convert import Gif2LiveError, check_live_photo, gif_to_live_photo, probe_source

    server = MCPServer(name="gif2live", instructions=INSTRUCTIONS)

    @server.tool(
        description=(
            "Convert a GIF/WebP/APNG animation or a short video into an Apple Live Photo "
            "(a still image plus a QuickTime movie sharing one asset identifier, with the "
            "still-image-time metadata track iOS requires). Returns the output paths, the "
            "asset id and the still time."
        )
    )
    def gif_to_live_photo_tool(
        source: str,
        output_dir: str | None = None,
        name: str | None = None,
        still_frame: int = 0,
        still_time: float | None = None,
        image_format: str = "jpeg",
        video_codec: str = "h264",
        fps: float | None = None,
        duration: float | None = None,
        audio: bool = True,
        pvt: bool = False,
    ) -> dict[str, Any]:
        try:
            result = gif_to_live_photo(
                source,
                output_dir,
                still_frame=still_frame,
                still_time=still_time,
                image_format=image_format,
                video_codec=video_codec,
                fps=fps,
                duration=duration,
                audio=audio,
                pvt=pvt,
                name=name,
            )
        except (Gif2LiveError, ValueError, FileNotFoundError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **result.to_dict()}

    @server.tool(
        description=(
            "Check whether an image + video pair is a valid Live Photo: shared asset "
            "identifier and presence of the still-image-time metadata track."
        )
    )
    def check_live_photo_tool(image_path: str, video_path: str) -> dict[str, Any]:
        try:
            return check_live_photo(image_path, video_path)
        except (ValueError, FileNotFoundError) as exc:
            return {"ok": False, "error": str(exc), "is_live_photo": False}

    @server.tool(
        description=(
            "Read the duration, frame rate, size and frame count of a GIF animation or "
            "video file, to choose parameters before converting it."
        )
    )
    def probe_source_tool(source: str) -> dict[str, Any]:
        try:
            info = probe_source(source)
        except Gif2LiveError as exc:
            return {"ok": False, "error": str(exc)}
        return {
            "ok": True,
            "path": info.path,
            "duration": info.duration,
            "fps": info.fps,
            "width": info.width,
            "height": info.height,
            "frames": info.frames,
        }

    return server


def main() -> None:
    """Run the MCP server on stdio."""
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
