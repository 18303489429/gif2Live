"""Smoke test for the stdio MCP server (skipped when the mcp SDK is not installed)."""

import asyncio
import json
import pathlib
import sys

import pytest

from tests.test_convert import make_gif  # noqa: E402  (shared helper)

mcp = pytest.importorskip("mcp", reason="the mcp SDK is not installed")


def test_mcp_server_exposes_tools_and_converts(tmp_path):
    if not hasattr(mcp, "Client"):  # pragma: no cover - mcp 1.x
        pytest.skip("this smoke test uses the mcp 2.x client API")

    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    source = make_gif(tmp_path / "anim.gif", frames=20)
    project_root = pathlib.Path(__file__).resolve().parent.parent
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "gif2live.mcp_server"],
        cwd=str(project_root),
    )

    async def run():
        async with Client(params) as client:
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            assert {"gif_to_live_photo_tool", "check_live_photo_tool", "probe_source_tool"} <= names

            probe = await client.call_tool("probe_source_tool", {"source": str(source)})
            assert json.loads(probe.content[0].text)["frames"] == 20

            convert = await client.call_tool(
                "gif_to_live_photo_tool",
                {"source": str(source), "output_dir": str(tmp_path / "out")},
            )
            payload = convert.structured_content
            assert payload["ok"] is True
            assert pathlib.Path(payload["image_path"]).exists()
            assert pathlib.Path(payload["video_path"]).exists()

            check = await client.call_tool(
                "check_live_photo_tool",
                {"image_path": payload["image_path"], "video_path": payload["video_path"]},
            )
            assert check.structured_content["is_live_photo"] is True
            assert check.structured_content["has_still_image_time_track"] is True

    asyncio.run(run())
