"""MCP server: lets an AI assistant (Claude Desktop, Claude Code, any MCP client) explore your TikTok statistics.

    tiktok-stats-mcp --accounts-dir comptes/                   # every comptes/*/tiktok-stats.toml
    tiktok-stats-mcp --account fr=path/to/tiktok-stats.toml    # or name accounts one by one

Everything is answered from the files `tiktok-stats` already collected (read-only, instant). Only
`refresh_stats` touches TikTok Studio: it starts a full collection in the background and returns at once;
`refresh_status` follows it.
"""
from __future__ import annotations

import argparse
import functools
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError, ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from . import data

INSTRUCTIONS = """\
Statistics of the TikTok accounts collected by tiktok-stats (TikTok Studio analytics: views, retention second by
second, audience gender/age/country, traffic sources, revenue). Column names are French:
vues = views, taux_likes_pct / taux_partages_pct / taux_commentaires_pct = likes / shares / comments per view (%),
retention_Ns_pct = % of viewers still watching at N s, temps_moyen_s = average watch time, vue_entiere_pct =
% who watched to the end, hommes_pct / femmes_pct = men / women, nouveaux_abonnes = new followers,
revenus_usd / rpm_usd = Creator Rewards revenue / per 1000 views, sujet = topic, dossier = local folder,
pays_principaux = main countries of the viewers (ISO codes, % of views); country_breakdown aggregates them.
Start with list_accounts, then account_summary. Videos younger than ~2 days are still gaining views: say so
before judging them. Data is as fresh as last_collected; refresh_stats is slow (20-40 min) and uses TikTok."""

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)

AccountName = Annotated[str, Field(description="Account name, as returned by list_accounts")]
VideoRef = Annotated[str, Field(description="Video id, local folder name, or an unambiguous piece of its topic")]

ACCOUNTS: dict[str, data.Account] = {}
JOBS: dict[str, dict] = {}  # account -> running/finished refresh


def _account(name: str) -> data.Account:
    if name not in ACCOUNTS:
        raise ValueError(f"Unknown account '{name}'. Known accounts: {', '.join(ACCOUNTS)}")
    return ACCOUNTS[name]


mcp = MCPServer(name="tiktok-stats", title="TikTok Stats", instructions=INSTRUCTIONS)


def tool(annotations: ToolAnnotations = READ_ONLY):
    """Registers a tool with structured (JSON) output. Expected failures (unknown account or column, ambiguous
    video, no data yet) reach the model as readable tool errors instead of a generic crash message."""
    def register(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except (ValueError, LookupError, FileNotFoundError) as e:
                raise ToolError(str(e)) from e
        return mcp.tool(annotations=annotations, structured_output=True)(wrapper)
    return register


# -- tools ------------------------------------------------------------------------------------------------
@tool()
def list_accounts() -> dict:
    """The TikTok accounts available, with their number of videos and the date of the last collection."""
    out = []
    for a in ACCOUNTS.values():
        try:
            n = len(a.videos())
        except FileNotFoundError:
            n = None
        out.append({"account": a.name, "videos": n, "last_collected": a.last_collected(),
                    "title": a.config.titre_consolidation})
    return {"accounts": out}


@tool()
def account_summary(account: AccountName,
                    top: Annotated[int, Field(ge=1, le=20, description="How many best / worst videos")] = 5) -> dict:
    """Overview of an account: totals, median of every key metric, best and worst videos by views."""
    return data.summary(_account(account), top)


@tool()
def search_videos(
    account: AccountName,
    text: Annotated[str | None, Field(description="Words to find in the topic, caption or folder")] = None,
    sort_by: Annotated[str, Field(description="Column to sort on, e.g. vues, retention_3s_pct, taux_partages_pct")]
    = "vues",
    descending: bool = True,
    min_views: int | None = None,
    published_after: Annotated[str | None, Field(description="YYYY-MM-DD, inclusive")] = None,
    published_before: Annotated[str | None, Field(description="YYYY-MM-DD, inclusive")] = None,
    limit: Annotated[int, Field(ge=1, le=200)] = 20,
) -> dict:
    """Find and rank videos: filter by words, views and publication dates, sort on any metric."""
    return data.search(_account(account), text, sort_by, descending, min_views, published_after,
                       published_before, limit)


@tool()
def get_video(account: AccountName, video: VideoRef,
              with_curve: Annotated[bool, Field(description="Include the second-by-second retention curve")]
              = True) -> dict:
    """Every collected metric of one video (audience, countries, traffic sources, revenue) + its retention curve."""
    acc = _account(account)
    v = acc.find(video)
    out = {k: x for k, x in v.items() if x is not None and not k.startswith("_")}
    # the table stores the country / city splits as text: give them as data
    out["countries"] = data.countries_of(v)
    if v.get("pays_payants"):
        out["paid_views_countries"] = [{"country": c, "pct": p} for c, p in data.split_pairs(v["pays_payants"])]
    if v.get("villes_US"):
        out["us_cities"] = [{"city": c, "pct": p} for c, p in data.split_pairs(v["villes_US"])]
    for k in ("pays_complets", "pays_principaux", "pays_payants", "villes_US"):
        out.pop(k, None)
    if with_curve:
        out["retention_curve"] = acc.retention_curve(v["video_id"])
    return out


@tool()
def country_breakdown(
    account: AccountName,
    country: Annotated[str | None, Field(description="ISO code (BR, PT, US…): also rank the videos by its share")]
    = None,
    text: Annotated[str | None, Field(description="Only the videos whose topic / caption contains these words")]
    = None,
    published_after: Annotated[str | None, Field(description="YYYY-MM-DD, inclusive")] = None,
    published_before: Annotated[str | None, Field(description="YYYY-MM-DD, inclusive")] = None,
    top: Annotated[int, Field(ge=1, le=100)] = 15,
) -> dict:
    """Where the views come from: views per country over the account (or the filtered videos), how many videos
    each country leads, and with `country` the videos ranked by that country's share of their views."""
    return data.country_breakdown(_account(account), country, text, published_after, published_before, top)


@tool()
def compare_videos(account: AccountName,
                   videos: Annotated[list[str], Field(min_length=2, max_length=10,
                                                      description="2 to 10 video ids / folders / topics")]) -> dict:
    """Side by side key metrics of several videos, with their retention at 1, 3, 5, 10, 20, 30, 45 and 60 s."""
    return data.compare(_account(account), videos)


@tool()
def performance_drivers(
    account: AccountName,
    target: Annotated[str, Field(description="Metric to explain, usually vues")] = "vues",
    min_age_days: Annotated[int, Field(ge=0, description="Ignore videos younger than this")] = 2,
) -> dict:
    """Which metrics rise and fall with the target across the account (Spearman rank correlation), strongest
    first, each tagged 'content signal' (retention, engagement…) or 'reach consequence' (audience mix that
    follows the views)."""
    return data.drivers(_account(account), target, min_age_days)


@tool(ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True))
def refresh_stats(account: AccountName) -> dict:
    """Start a full collection from TikTok Studio for this account, in the background (20-40 min). Needs the
    account's Chrome profile logged in. Returns immediately; poll refresh_status. One run per account at a time."""
    acc = _account(account)
    job = JOBS.get(account)
    if job and job["process"].poll() is None:
        return {"account": account, "status": "already running", "started": job["started"], "log": job["log"]}
    log = acc.config.data_dir / f"mcp_refresh_{datetime.now():%Y-%m-%d_%Hh%M}.log"
    conf = str(acc.config.fichier) if acc.config.fichier else None
    base = [sys.executable, "-m", "tiktok_stats", *(["-c", conf] if conf else [])]
    # same sequence as a manual collection: a windowless Chrome if none answers (closed again at the end, as it
    # may share its profile with other tools), then stats, revenue and the consolidated table
    cmd = lambda *step: " ".join(shlex.quote(x) for x in base + list(step))
    port = acc.config.cdp_port
    script = (f"started=0; curl -s -m 2 {shlex.quote(acc.config.cdp_url)}/json/version >/dev/null || "
              f"{{ {cmd('chrome', '--fond')} && started=1; }}; "
              f"{cmd('tout')} && {cmd('revenus')} && {cmd('consolider')}; rc=$?; "
              f"[ $started = 1 ] && pkill -f 'remote-debugging-port={port}'; exit $rc")
    f = log.open("w", encoding="utf-8")
    proc = subprocess.Popen(["/bin/sh", "-c", script], stdout=f, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONUNBUFFERED": "1"},
                            start_new_session=True)
    JOBS[account] = {"process": proc, "started": datetime.now().isoformat(timespec="seconds"), "log": str(log)}
    return {"account": account, "status": "started", "log": str(log)}


@tool()
def refresh_status(account: AccountName) -> dict:
    """Progress of the last refresh_stats of this account: running / finished / failed, with the log's last lines."""
    _account(account)
    job = JOBS.get(account)
    if not job:
        return {"account": account, "status": "no refresh started by this server"}
    code = job["process"].poll()
    try:
        tail = open(job["log"], encoding="utf-8", errors="replace").read()[-1500:]
    except OSError:
        tail = ""
    status = "running" if code is None else ("finished" if code == 0 else f"failed (exit code {code})")
    return {"account": account, "status": status, "started": job["started"], "log_tail": tail}


# -- resources --------------------------------------------------------------------------------------------
@mcp.resource("tiktok-stats://accounts", name="accounts", mime_type="application/json",
              description="The configured accounts")
def accounts_resource() -> str:
    return json.dumps(list_accounts(), ensure_ascii=False, indent=1)


@mcp.resource("tiktok-stats://{account}/videos.csv", name="videos-table", mime_type="text/csv",
              description="The whole consolidated table of an account (one row per video, ';' separated)")
def table_resource(account: str) -> str:
    acc = ACCOUNTS.get(account)
    if not acc or not acc.csv_path.exists():
        raise ResourceNotFoundError(f"No table for account '{account}'")
    return acc.csv_path.read_text(encoding="utf-8-sig")


@mcp.resource("tiktok-stats://{account}/video/{video_id}", name="video", mime_type="application/json",
              description="All metrics and the retention curve of one video")
def video_resource(account: str, video_id: str) -> str:
    try:
        return json.dumps(get_video(account, video_id), ensure_ascii=False, indent=1)
    except ToolError as e:
        raise ResourceNotFoundError(str(e)) from e


# -- prompts ----------------------------------------------------------------------------------------------
@mcp.prompt(title="Audit an account")
def audit_account(account: str) -> str:
    """Full performance audit of an account: what works, what doesn't, what to publish next."""
    return f"""Audit the TikTok account "{account}" with the tiktok-stats tools.
1. account_summary: volume, medians, best and worst videos. Note last_collected and leave out videos under
   2 days old from any verdict.
2. performance_drivers on vues: which content signals (retention at 3 s / 10 s, share rate, watch-through…)
   separate the hits from the flops. Ignore 'reach consequence' metrics as causes.
3. compare_videos on the 3 best and 3 worst: where do their retention curves split?
4. country_breakdown: where the views come from, and which videos reach beyond the main country.
5. Look for patterns in topics (search_videos with words that recur in the hits), audience gender and
   publication hour.
Finish with 3 concrete recommendations for the next videos, each backed by numbers from the tools."""


@mcp.prompt(title="Diagnose a video")
def diagnose_video(account: str, video: str) -> str:
    """Why did this video perform the way it did, compared with the rest of the account?"""
    return f"""Diagnose the video "{video}" of the TikTok account "{account}".
1. get_video for all its metrics and its retention curve; account_summary for the account's medians.
2. Compare it with the medians: views, retention at 3 s and 10 s, average watch time, share and comment rates,
   audience gender and countries (is it reaching the usual countries?), For You share.
3. Read the retention curve: where are the steep drops (second and size)? A drop in the first 3 s is the hook,
   a slow bleed is the rhythm, a late cliff is the ending.
4. compare_videos with the 2 videos of the account closest in topic (search_videos).
Conclude in a few lines: the most likely reasons, and what to change in a similar video."""


# -- entry point ------------------------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(prog="tiktok-stats-mcp", description="MCP server (stdio) over tiktok-stats data")
    ap.add_argument("--account", action="append", default=[], metavar="NAME=TOML",
                    help="an account: name=path/to/tiktok-stats.toml (repeatable)")
    ap.add_argument("--accounts-dir", default=os.environ.get("TIKTOK_STATS_ACCOUNTS_DIR"),
                    help="folder whose */tiktok-stats.toml are all accounts (env TIKTOK_STATS_ACCOUNTS_DIR)")
    a = ap.parse_args(argv)
    ACCOUNTS.update(data.load_accounts(a.account, a.accounts_dir))
    mcp.run("stdio")


if __name__ == "__main__":
    main()
