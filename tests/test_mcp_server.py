"""End-to-end through the MCP protocol, with the SDK's in-process client."""
import json

import pytest
from mcp import Client

from tiktok_stats import data, mcp_server

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def server(accounts_dir):
    mcp_server.ACCOUNTS.clear()
    mcp_server.ACCOUNTS.update(data.load_accounts(accounts_dir=str(accounts_dir)))
    yield mcp_server.mcp
    mcp_server.ACCOUNTS.clear()


async def call(server, tool, **args):
    async with Client(server) as c:
        r = await c.call_tool(tool, args)
    assert not r.is_error, r.content
    return r.structured_content


async def test_tools_are_listed_with_annotations(server):
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert {"list_accounts", "account_summary", "search_videos", "get_video", "compare_videos",
            "performance_drivers", "refresh_stats", "refresh_status"} <= set(tools)
    assert tools["get_video"].annotations.read_only_hint is True
    assert tools["refresh_stats"].annotations.read_only_hint is False
    assert tools["refresh_stats"].annotations.open_world_hint is True


async def test_list_accounts(server):
    r = await call(server, "list_accounts")
    assert {a["account"]: a["videos"] for a in r["accounts"]} == {"demo": 11, "other": 11}


async def test_get_video_with_curve(server):
    r = await call(server, "get_video", account="demo", video="wonders")
    assert r["vues"] == 1400000 and len(r["retention_curve"]) == 61


async def test_search_and_drivers(server):
    r = await call(server, "search_videos", account="demo", text="state", limit=2)
    assert r["matches"] == 8 and len(r["videos"]) == 2
    r = await call(server, "performance_drivers", account="demo")
    assert r["correlations"][0]["spearman"] != 0


async def test_errors_come_back_as_tool_errors(server):
    async with Client(server) as c:
        r = await c.call_tool("account_summary", {"account": "nope"})
        assert r.is_error and "Unknown account" in r.content[0].text
        r = await c.call_tool("get_video", {"account": "demo", "video": "of every state"})
        assert r.is_error and "matches" in r.content[0].text


async def test_resources(server):
    async with Client(server) as c:
        templates = {t.uri_template for t in (await c.list_resource_templates()).resource_templates}
        assert "tiktok-stats://{account}/video/{video_id}" in templates
        r = await c.read_resource("tiktok-stats://demo/video/7700000000000000002")
        assert json.loads(r.contents[0].text)["dossier"] == "legends"
        r = await c.read_resource("tiktok-stats://demo/videos.csv")
        assert r.contents[0].text.startswith("dossier;video_id")


async def test_prompts(server):
    async with Client(server) as c:
        names = {p.name for p in (await c.list_prompts()).prompts}
        assert names == {"audit_account", "diagnose_video"}
        r = await c.get_prompt("diagnose_video", {"account": "demo", "video": "famous"})
        assert "retention curve" in r.messages[0].content.text


async def test_refresh_status_without_job(server):
    r = await call(server, "refresh_status", account="demo")
    assert r["status"].startswith("no refresh")


async def test_unknown_video_resource_is_not_found(server):
    from mcp import MCPError
    async with Client(server) as c:
        with pytest.raises(MCPError, match="No video"):
            await c.read_resource("tiktok-stats://demo/video/123")


async def test_get_video_gives_countries_as_data(server):
    r = await call(server, "get_video", account="demo", video="wonders", with_curve=False)
    assert r["countries"][0] == {"country": "BR", "views_pct": 95.0, "views": 1330000}
    assert r["paid_views_countries"][0] == {"country": "US", "pct": 70.0}
    assert r["us_cities"][0]["city"] == "Miami"
    assert "pays_complets" not in r


async def test_country_breakdown_tool(server):
    r = await call(server, "country_breakdown", account="demo", country="PT", top=3)
    assert [c["country"] for c in r["countries"]][0] == "BR" and len(r["countries"]) == 3
    assert r["videos_by_country_share"][0]["country_pct"] == 30.0
