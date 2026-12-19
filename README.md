# 📊 tiktok-stats

Collects the full analytics of a TikTok account from TikTok Studio (no official API) and serves them to AI assistants through a **Model Context Protocol (MCP) server**, so you can ask Claude *why* a video worked.

---

<div align="center">

```mermaid
flowchart LR
    A["TikTok Studio<br/>(logged-in Chrome)"] -- "CDP: insight<br/>responses" --> B["tiktok-stats<br/>collector"]
    B --> C[("raw JSON snapshots<br/>+ consolidated CSV")]
    C --> D["MCP server<br/>tiktok-stats-mcp"]
    D <-->|"tools · resources · prompts"| E["Claude Desktop /<br/>Claude Code / any MCP client"]
```

<p><em>The collector reads TikTok Studio's own analytics responses; the MCP server answers from the collected files, instantly and read-only.</em></p>
</div>

> **Ask your stats in plain language.** *"Why did this video stall at 5 k views while the previous one reached 1.4 M?"* ·
> *"Which topics keep more than half of the viewers after 10 seconds?"* · *"Which videos travel beyond Brazil, and
> to which countries?"* · *"Audit the account and tell me what to publish next."*

---

## Overview & Goals

- **Complete Analytics Without an API**: TikTok has no public analytics API for creators. The tool plugs into a Chrome session already logged in to TikTok Studio through the Chrome DevTools Protocol (CDP) and records the `insight` JSON responses the analytics pages load: views, second-by-second retention, watch time, completion rate, traffic sources, audience country / gender / age, new followers and Creator Rewards revenue.
- **AI-Ready Data (MCP)**: A Model Context Protocol server turns the collected data into tools an assistant can call, with structured (JSON) answers, so questions about the account no longer require spreadsheets or ad-hoc scripts.
- **Analysis, Not Just Retrieval**: Beyond lookups, the server ranks what drives the views (rank correlations, tagged by cause vs. consequence), breaks the audience down by country and compares retention curves second by second.
- **Project-Independent**: Installed once; each project or account has its own `tiktok-stats.toml`, and one MCP server can serve several accounts.

---

## Technical Stack

- **Language**: Python 3.11+
- **Browser Automation**: Playwright over the Chrome DevTools Protocol (your own Chrome, no bundled browser)
- **AI Integration**: Model Context Protocol, official Python SDK v2 (`MCPServer`), stdio transport
- **Data**: CSV / JSON, standard library statistics (Spearman rank correlation with tie handling)
- **Testing & CI**: pytest + anyio, MCP in-process client, GitHub Actions (Python 3.11 and 3.13)

---

## Key Features

### MCP Server (`tiktok-stats-mcp`)

| Kind | Name | What it gives the assistant |
| :--- | :--- | :--- |
| tool | `list_accounts` | Accounts, number of videos, date of the last collection |
| tool | `account_summary` | Totals, median of every key metric, best and worst videos |
| tool | `search_videos` | Filter by words, views and dates; rank on any metric |
| tool | `get_video` | Every metric of a video, countries as data, second-by-second retention curve |
| tool | `compare_videos` | 2 to 10 videos side by side, retention at 1 / 3 / 5 / 10 / 20 / 30 / 45 / 60 s |
| tool | `country_breakdown` | Views per country, videos each country leads, videos ranked by one country's share |
| tool | `performance_drivers` | Metrics that rise and fall with the views, each tagged *content signal* or *reach consequence* |
| tool | `refresh_stats` / `refresh_status` | Full collection from TikTok Studio, run in the background |
| resource | `tiktok-stats://{account}/videos.csv`, `…/video/{id}` | The consolidated table, one video as JSON |
| prompt | `audit_account`, `diagnose_video` | Guided audit ending in recommendations backed by numbers; diagnosis of one video (hook, rhythm, ending) |

- **Read-Only by Default**: Every analysis tool answers from the collected files, never from TikTok, so the assistant can call them freely and instantly. Tool annotations (`readOnlyHint`, `openWorldHint`) tell the client which tool has side effects.
- **Long Jobs Done Right**: A collection takes 20 to 40 minutes, too long for a tool call. `refresh_stats` starts it in the background and returns at once; `refresh_status` follows it. A Chrome started for the job is closed at the end.
- **Cause vs. Consequence**: In `performance_drivers`, audience mix and traffic sources are tagged *reach consequence*. They follow the views (a video pushed to strangers by the For You feed has fewer followers among its viewers) and must not be read as causes.
- **Forgiving Lookups, Readable Errors**: A video can be named by id, local folder or a piece of its topic. Ambiguous or unknown references come back as tool errors listing the candidates, so the model corrects itself.

### Collector (`tiktok-stats`)

- **Whole-Account Collection**: Lists every public video from the Content page, matches each caption to a local project folder, collects each video, then rebuilds a consolidated table (`stats_completes.csv` / `.md`).
- **Audience & Revenue**: Opens the Viewers tab for countries, gender and age; reads the Monetization page for revenue per day and per video, RPM and the countries of paid views.
- **Never Steals Focus**: Tabs open in the background (or in a minimised window, or a windowless Chrome with `chrome --fond`): collection runs while you work.
- **Offline Replay**: Raw responses are archived; `--hors-ligne` rebuilds every table from them without contacting TikTok, and `decouverte` maps new fields when TikTok changes its API.

---

## Development Steps

1. **Network Interception (`releve.py`)**:
   - Capture of the `insight` responses of each video's analytics page over CDP, merged into one record; retention curve, hourly views, traffic sources.
2. **Account Crawl & Matching (`tout.py`)**:
   - Scraping of the Content page, public / private filtering, fuzzy matching of captions to local folders (`videos.txt`, kept editable by hand).
3. **Consolidation (`consolider.py`, `champs.py`)**:
   - One row per video with engagement ratios, retention at 1 / 3 / 5 / 10 s, country split (configurable target countries), US cities, traffic sources, audience age and gender.
4. **Revenue (`revenus.py`)**:
   - Creator Rewards per day and per video, RPM and paid-view countries from the Monetization page.
5. **MCP Server (`data.py`, `mcp_server.py`)**:
   - A read-only data layer over the collected files (typed rows, lookups, search, summaries, Spearman drivers, country aggregation), exposed as MCP tools, resources and prompts, with a background job for collections.

---

## Quick Start

### Installation

```bash
git clone https://github.com/nicolas-btd/tiktok-stats.git
pipx install -e "./tiktok-stats[mcp]"
```

`-e` (editable mode): changes to the code are picked up immediately. No `playwright install` needed: the tool drives your own Chrome.

### Collecting the Statistics

```bash
cd ~/my-project
tiktok-stats init        # creates tiktok-stats.toml, adjust the folders
tiktok-stats chrome      # opens Chrome on TikTok Studio: log in by hand once (the profile keeps the session)
tiktok-stats tout        # collects the whole account, then builds the consolidated table
```

The tool never handles passwords or captchas: you log in yourself, once, in the dedicated Chrome profile.

### Connecting an AI Assistant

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

`--accounts-dir DIR` serves every `DIR/*/tiktok-stats.toml` as an account named after its folder; `--account name=path` (repeatable) names them one by one. See [MCP.md](MCP.md) for the design notes.

### Tests

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

The tests build a small synthetic account (no real data in the repository) and cover the data layer and the whole MCP surface (tools, annotations, errors, resources, prompts) through the SDK's in-process client.

---

## Reference

### Commands

| Command | Role |
| :--- | :--- |
| `init` | Creates a template `tiktok-stats.toml` in the current folder |
| `config` | Prints the resolved configuration (absolute paths) |
| `chrome [--fond]` | Starts Chrome with the debugging port and the configured profile; `--fond`: no window at all |
| `tout [--liste] [--sans-consolidation]` | Lists the account, matches videos to folders (`videos.txt`), collects every video, rebuilds the consolidated table |
| `releve [ID…] [--hors-ligne]` | Collects the videos of `videos.txt` or the given ids; `--hors-ligne` replays the latest raw JSON |
| `consolider` | Rebuilds `stats_completes.csv` / `.md` from the latest snapshot of each video |
| `revenus [ID…] [--limite N] [--hors-ligne]` | Revenue per day (account and video), RPM and paid-view countries → `revenus*.csv` |
| `decouverte [ID…]` | Captures every JSON response of an analytics page and lists useful fields (when TikTok changes its API) |
| `explorer [file]` | Prints the structure of a raw snapshot |

### Configuration (`tiktok-stats.toml`)

Looked up in the current folder, then its parents (`-c path` to force one). Paths are relative to the file.

| Key | Default | Role |
| :--- | :--- | :--- |
| `videos_dir` | `videos` | Local video folders; each one receives `stats.md` and `stats.csv` |
| `data_dir` | `stats-tiktok` | `videos.txt`, `suivi.csv`, `vues_par_heure.csv`, `stats_brutes/` |
| `consolidation_dir` | `.` | Where `stats_completes.csv` / `.md` are written |
| `cdp_url` | `http://127.0.0.1:9222` | Chrome DevTools address |
| `chrome_profile` | `~/.tiktok-stats/chrome-profile` | Chrome profile that keeps the TikTok session |
| `marqueurs` | `script.txt`, `stats.md`, … | Files that mark a folder as a video folder |
| `mots_ignores` | `[]` | Recurring words (hashtags…) ignored when matching captions to folders |
| `seuil_association` | `0.6` | Minimum share of caption keywords found in the folder name |
| `titre_consolidation` | — | Title of `stats_completes.md` |
| `pays_cibles` | `["FR", "US"]` | Countries tracked as columns (share of views, views, share of paid views) |
| `[sujets]` | — | `"folder" = "Readable topic"` for the consolidated table |

### Output Files

| File | Content |
| :--- | :--- |
| `<consolidation_dir>/stats_completes.csv` / `.md` | One row per public video: engagement, retention, countries, US cities, traffic sources, searches, new vs. returning viewers, age, gender, revenue, RPM |
| `<data_dir>/suivi.csv` | Every snapshot of every video |
| `<data_dir>/vues_par_heure.csv` | Views hour by hour |
| `<data_dir>/stats_brutes/` | Archived raw JSON, replayable offline |
| `<data_dir>/revenus*.csv` | Revenue per video and per day |
| `<videos_dir>/<folder>/stats.md` / `stats.csv` | Per-video dashboard (summary, retention, hourly views, traffic sources) and history |

`videos.txt` (written by `tout`, editable by hand, corrections are kept): one line per video, `ID [folder]  # caption`.

---

> **Note:** For analysing your own accounts. The tool reads the analytics TikTok Studio already shows you, in your own logged-in browser; it does not post, like or interact with anything.
