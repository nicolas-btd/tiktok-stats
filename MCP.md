# tiktok-stats MCP server

Ask an AI assistant about your TikTok analytics in plain language:

> *Why did the "famous people" video flop while "natural wonders" reached 1.4 M views?*
> *Which topics keep more than half of the viewers after 10 seconds?*
> *Which videos travel beyond Brazil, and to which countries?*
> *Audit my Brazilian account and tell me what to publish next.*

`tiktok-stats-mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server over the data that
`tiktok-stats` collects from TikTok Studio (views, second-by-second retention, audience gender / age / country,
country split of the views, traffic sources, Creator Rewards revenue). Any MCP client (Claude Desktop, Claude Code, …) can then query it.

## Design

- **Read-only by default, instant.** Every analysis tool answers from the files already collected
  (`stats_completes.csv` + raw insight snapshots). Nothing hits TikTok, so the assistant can call them freely.
- **One action with side effects, made explicit.** `refresh_stats` is the only tool that touches TikTok Studio.
  Its annotations say so (`readOnlyHint: false`, `openWorldHint: true`), so clients ask before running it. A
  full collection takes 20 to 40 minutes, longer than any tool call should block. The tool starts it in the
  background and returns at once; `refresh_status` then follows its progress.
- **Analysis, not just retrieval.** `performance_drivers` ranks the metrics that rise and fall with the views
  (Spearman rank correlation, robust to the heavy-tailed distribution of views). Each metric is tagged
  *content signal* (retention, share rate…, which the creator controls) or *reach consequence* (audience
  mix, traffic sources, which follow the views rather than cause them). Without that tag, an assistant
  reads "fewer followers among viewers" as a cause of success.
- **Forgiving lookups, explicit failures.** A video can be named by id, folder or a piece of its topic. Ambiguous
  or unknown references come back as tool errors that list the candidates, so the model can retry by itself.
- **Several accounts** (one `tiktok-stats.toml` each) in one server.

| Kind | Name | What it does |
|---|---|---|
| tool | `list_accounts` | accounts, number of videos, date of the last collection |
| tool | `account_summary` | totals, medians of every key metric, best and worst videos |
| tool | `search_videos` | filter (words, views, dates) and rank on any metric |
| tool | `get_video` | every metric of a video (countries, paid-view countries, US cities as data) + its retention curve |
| tool | `country_breakdown` | where the views come from: views per country, videos each country leads, videos ranked by a country's share |
| tool | `compare_videos` | 2 to 10 videos side by side, retention at 1/3/5/10/20/30/45/60 s |
| tool | `performance_drivers` | metrics correlated with views (or any target), tagged |
| tool | `refresh_stats` / `refresh_status` | background collection from TikTok Studio |
| resource | `tiktok-stats://accounts` | the accounts |
| resource | `tiktok-stats://{account}/videos.csv` | the whole consolidated table |
| resource | `tiktok-stats://{account}/video/{video_id}` | one video as JSON |
| prompt | `audit_account` | guided audit ending in 3 recommendations backed by numbers |
| prompt | `diagnose_video` | why one video did what it did (hook, rhythm, ending) |

## Install

```bash
pipx install "tiktok-stats[mcp] @ git+https://github.com/nicolas-btd/tiktok-stats"
```

Collect the statistics once with `tiktok-stats tout` (see README.md), then register the server.

**Claude Code**

```bash
claude mcp add tiktok-stats -- tiktok-stats-mcp --accounts-dir /path/to/accounts
```

**Claude Desktop** (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "tiktok-stats": {
      "command": "tiktok-stats-mcp",
      "args": ["--account", "main=/path/to/tiktok-stats.toml"]
    }
  }
}
```

`--accounts-dir DIR` makes every `DIR/*/tiktok-stats.toml` an account named after its folder. `--account
name=path` (repeatable) names them one by one. Without either, the server uses the `tiktok-stats.toml` found
from the current directory.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

The tests build a small fake account (no real data in the repository). They cover the data layer and then
the whole MCP surface (tools, annotations, errors, resources, prompts) through the SDK's in-process client.
Built on the MCP Python SDK v2 (`MCPServer`).
