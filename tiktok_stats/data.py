"""Read-only access to the statistics already collected (stats_completes.csv + raw insight JSON).

This layer never talks to TikTok: it answers from the files written by `tiktok-stats tout` / `consolider`,
so it is fast and safe to call as often as needed. It is the engine behind the MCP server (mcp_server.py)
and is tested on its own (tests/).
"""
from __future__ import annotations

import csv
import json
import re
import statistics
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .config import Config, charger
from .releve import courbe_retention, fusionner

CSV_NAME = "stats_completes.csv"

# Compact view of a video: what matters to judge it at a glance
KEY_FIELDS = [
    "video_id", "dossier", "date_publication", "heure_publication", "sujet", "duree_s", "vues",
    "taux_likes_pct", "taux_partages_pct", "taux_commentaires_pct", "nouveaux_abonnes",
    "retention_3s_pct", "retention_10s_pct", "temps_moyen_s", "vue_entiere_pct",
    "hommes_pct", "femmes_pct", "pays_principaux", "revenus_usd", "rpm_usd",
]
# Columns that are counts scaled by the views themselves: correlating them with the views says nothing
VIEW_DERIVED = re.compile(r"^(vues.*|likes|commentaires|partages|favoris|nouveaux_abonnes|spectateurs_uniques|"
                          r"temps_total_h|revenus.*|abonnes_compte|recherches|video_id|_.*)$")
# Audience mix and traffic sources: mostly a CONSEQUENCE of reach (a video pushed to strangers by the For You
# feed has fewer followers among its viewers), not something the content controls
REACH_CONSEQUENCE = re.compile(r"^(spectateurs_abonnes_pct|spectateurs_fideles_pct|nouveaux_spectateurs_pct|"
                               r"pour_toi_pct|src_.*|pct_.*|france_pct|usd_1000_vues|rpm_usd|payant_.*)$")
TEXT_FIELDS = {"dossier", "video_id", "date_publication", "heure_publication", "sujet", "pays_principaux",
               "pays_complets", "villes_US", "legende", "devise", "pays_payants", "privee"}


def _number(v: str):
    if v is None or v == "":
        return None
    try:
        f = float(v.replace(",", "."))
    except ValueError:
        return v
    return int(f) if f.is_integer() and "." not in v and "," not in v else f


def split_pairs(s: str | None) -> list[tuple[str, float]]:
    """"BR 88.8 · US 3.4 · Others 2.8" (or "BR 89%") -> [("BR", 88.8), ("US", 3.4), ("Others", 2.8)]."""
    out = []
    for part in (s or "").split("·"):
        m = re.match(r"\s*(.+?)\s+(-?[\d.,]+)\s*%?\s*$", part)
        if m:
            out.append((m.group(1), float(m.group(2).replace(",", "."))))
    return out


def countries_of(v: dict) -> list[dict]:
    """Share of the video's views per country (ISO code; "Others" = what TikTok does not detail)."""
    views = v.get("vues") or 0
    return [{"country": c, "views_pct": p, "views": round(views * p / 100)}
            for c, p in split_pairs(v.get("pays_complets") or v.get("pays_principaux"))]


def _fold(s: str) -> str:
    """Lower case without accents, for forgiving text matching."""
    return unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().lower()


@dataclass
class Account:
    name: str
    config: Config

    @property
    def csv_path(self) -> Path:
        return self.config.consolidation_dir / CSV_NAME

    # -- loading -----------------------------------------------------------------------------------------
    def videos(self) -> list[dict]:
        """Every video of the consolidated table, numbers converted, empty cells as None."""
        if not self.csv_path.exists():
            raise FileNotFoundError(f"No {CSV_NAME} for account '{self.name}' ({self.csv_path}). "
                                    "Run `tiktok-stats tout` first (or the refresh_stats tool).")
        with self.csv_path.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f, delimiter=";"))
        out = []
        for r in rows:
            row = {k: (v if k in TEXT_FIELDS else _number(v)) if v != "" else None for k, v in r.items()}
            if d := _published(row):  # the table writes DD/MM/YYYY: expose ISO dates
                row["date_publication"] = d.isoformat()
            out.append(row)
        return out

    def last_collected(self) -> str | None:
        """Date of the most recent raw snapshot (file names end with _YYYY-MM-DD_HHhMM.json)."""
        stamps = [m.group(1) for f in self.config.brutes.glob("*.json")
                  if (m := re.search(r"_(\d{4}-\d{2}-\d{2}_\d{2}h\d{2})\.json$", f.name))]
        return max(stamps).replace("_", " ").replace("h", ":") if stamps else None

    # -- lookups -----------------------------------------------------------------------------------------
    def find(self, ref: str) -> dict:
        """A video by id, by local folder, or by a fragment of its subject / caption (must be unambiguous)."""
        vids = self.videos()
        ref = str(ref).strip()
        for key in ("video_id", "dossier"):
            hit = [v for v in vids if str(v.get(key) or "") == ref]
            if hit:
                return hit[0]
        q = _fold(ref)
        hit = [v for v in vids if q in _fold(v.get("sujet") or "") or q in _fold(v.get("legende") or "")]
        if len(hit) == 1:
            return hit[0]
        if not hit:
            raise LookupError(f"No video matches '{ref}' in account '{self.name}'.")
        names = "; ".join(f"{v['video_id']} ({v.get('sujet')})" for v in hit[:8])
        raise LookupError(f"'{ref}' matches {len(hit)} videos, be more specific or use an id: {names}")

    def retention_curve(self, video_id: str) -> list[dict]:
        """Second-by-second share of viewers still watching, from the latest raw snapshot."""
        files = sorted(self.config.brutes.glob(f"{video_id}_*.json"))
        if not files:
            return []
        d = fusionner(json.loads(files[-1].read_text()))
        return [{"second": s, "viewers_pct": round(p, 1)} for s, p in courbe_retention(d)]


def key_view(v: dict) -> dict:
    return {k: v.get(k) for k in KEY_FIELDS if k in v}


def _published(v: dict) -> date | None:
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(v.get("date_publication") or "", fmt).date()
        except ValueError:
            pass
    return None


def search(acc: Account, text: str | None = None, sort_by: str = "vues", descending: bool = True,
           min_views: int | None = None, published_after: str | None = None,
           published_before: str | None = None, limit: int = 20) -> dict:
    vids = acc.videos()
    if vids and sort_by not in vids[0]:
        raise ValueError(f"Unknown column '{sort_by}'. Available: {', '.join(numeric_columns(vids))}")
    if text:
        q = _fold(text)
        vids = [v for v in vids if q in _fold(v.get("sujet") or "") or q in _fold(v.get("legende") or "")
                or q in _fold(v.get("dossier") or "")]
    if min_views is not None:
        vids = [v for v in vids if (v.get("vues") or 0) >= min_views]
    for bound, keep in ((published_after, lambda d, b: d >= b), (published_before, lambda d, b: d <= b)):
        if bound:
            b = date.fromisoformat(bound)
            vids = [v for v in vids if (d := _published(v)) and keep(d, b)]
    missing = [v for v in vids if not isinstance(v.get(sort_by), (int, float))]
    ranked = sorted((v for v in vids if isinstance(v.get(sort_by), (int, float))),
                    key=lambda v: v[sort_by], reverse=descending) + missing
    return {"account": acc.name, "matches": len(ranked), "sorted_by": sort_by,
            "videos": [key_view(v) for v in ranked[:max(1, min(limit, 200))]]}


def numeric_columns(vids: list[dict]) -> list[str]:
    cols = []
    for k in vids[0] if vids else []:
        if k not in TEXT_FIELDS and any(isinstance(v.get(k), (int, float)) for v in vids):
            cols.append(k)
    return cols


def summary(acc: Account, top: int = 5) -> dict:
    vids = acc.videos()
    if not vids:
        return {"account": acc.name, "videos": 0}
    views = [v.get("vues") or 0 for v in vids]
    by_views = sorted(vids, key=lambda v: v.get("vues") or 0, reverse=True)
    dates = sorted(d for v in vids if (d := _published(v)))

    def med(col):
        xs = [v[col] for v in vids if isinstance(v.get(col), (int, float))]
        return round(statistics.median(xs), 2) if xs else None

    return {
        "account": acc.name,
        "videos": len(vids),
        "first_published": dates[0].isoformat() if dates else None,
        "last_published": dates[-1].isoformat() if dates else None,
        "last_collected": acc.last_collected(),
        "total_views": sum(views),
        "median": {c: med(c) for c in ["vues", "taux_likes_pct", "taux_partages_pct", "retention_3s_pct",
                                       "retention_10s_pct", "temps_moyen_s", "vue_entiere_pct", "duree_s",
                                       "hommes_pct", "rpm_usd"]},
        "total_revenue_usd": round(sum(v.get("revenus_usd") or 0 for v in vids), 2),
        "top": [key_view(v) for v in by_views[:top]],
        "bottom": [key_view(v) for v in by_views[-top:][::-1]],
    }


def compare(acc: Account, refs: list[str]) -> dict:
    if not 2 <= len(refs) <= 10:
        raise ValueError("Give between 2 and 10 videos to compare.")
    vids = [acc.find(r) for r in refs]
    out = []
    for v in vids:
        curve = {p["second"]: p["viewers_pct"] for p in acc.retention_curve(v["video_id"])}
        row = key_view(v)
        row["retention_at"] = {f"{s}s": curve.get(s) for s in (1, 3, 5, 10, 20, 30, 45, 60) if s in curve}
        out.append(row)
    return {"account": acc.name, "videos": out}


def country_breakdown(acc: Account, country: str | None = None, text: str | None = None,
                      published_after: str | None = None, published_before: str | None = None,
                      top: int = 15) -> dict:
    """Where the views come from, over the whole account (or the videos matching the filters): views per
    country summed over the videos, and the number of videos each country leads. With `country`, also the
    videos ranked by that country's share of views (which topics travel there, which stay local)."""
    vids = search(acc, text=text, published_after=published_after, published_before=published_before,
                  limit=10 ** 6)["videos"]
    ids = {v["video_id"] for v in vids}
    rows = [v for v in acc.videos() if v["video_id"] in ids and v.get("vues")]
    totals: dict[str, float] = {}
    leads: dict[str, int] = {}
    with_data = 0
    for v in rows:
        cs = countries_of(v)
        if not cs:
            continue
        with_data += 1
        for c in cs:
            totals[c["country"]] = totals.get(c["country"], 0) + c["views"]
        best = max((c for c in cs if c["country"] != "Others"), key=lambda c: c["views_pct"], default=None)
        if best:
            leads[best["country"]] = leads.get(best["country"], 0) + 1
    grand = sum(totals.values()) or 1
    out = {
        "account": acc.name,
        "videos_with_country_data": with_data,
        "videos_without": len(rows) - with_data,
        "countries": [{"country": c, "views": round(n), "views_pct": round(n / grand * 100, 2),
                       "videos_led": leads.get(c, 0)}
                      for c, n in sorted(totals.items(), key=lambda x: -x[1])[:max(1, top)]],
        "note": "Views per country are estimated from each video's country shares (rounded by TikTok).",
    }
    if country:
        cc = country.upper()
        ranked = []
        for v in rows:
            share = next((c["views_pct"] for c in countries_of(v) if c["country"].upper() == cc), None)
            if share is not None or countries_of(v):
                ranked.append({**{k: v.get(k) for k in ("video_id", "sujet", "date_publication", "vues")},
                               "country_pct": share or 0.0, "country_views": round((v.get("vues") or 0)
                                                                                   * (share or 0) / 100)})
        ranked.sort(key=lambda r: -r["country_pct"])
        out["country"] = cc
        out["videos_by_country_share"] = ranked
    return out


def _ranks(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1  # ties share their mean rank
        i = j + 1
    return r


def spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    try:
        return statistics.correlation(rx, ry)
    except statistics.StatisticsError:  # a constant column
        return None


def drivers(acc: Account, target: str = "vues", min_age_days: int = 2, min_videos: int = 8) -> dict:
    """Which metrics move together with `target` across the account's videos (Spearman rank correlation).

    Videos younger than `min_age_days` are left out: their numbers are still climbing. Columns that are
    mere counts scaled by the views (likes, views per country, revenue…) are skipped as trivially related.
    """
    today = date.today()
    vids = [v for v in acc.videos() if v.get("vues")
            and ((d := _published(v)) is None or (today - d).days >= min_age_days)]
    if vids and target not in vids[0]:
        raise ValueError(f"Unknown column '{target}'.")
    results = []
    for col in numeric_columns(vids):
        if col == target or (target == "vues" and VIEW_DERIVED.match(col)):
            continue
        pairs = [(v[col], v[target]) for v in vids
                 if isinstance(v.get(col), (int, float)) and isinstance(v.get(target), (int, float))]
        if len(pairs) < min_videos:
            continue
        rho = spearman([p[0] for p in pairs], [p[1] for p in pairs])
        if rho is not None:
            results.append({"metric": col, "spearman": round(rho, 3), "videos": len(pairs),
                            "kind": "reach consequence" if REACH_CONSEQUENCE.match(col) else "content signal"})
    results.sort(key=lambda r: -abs(r["spearman"]))
    return {"account": acc.name, "target": target, "videos_considered": len(vids),
            "note": ("Correlation, not causation. |rho| > 0.5 is strong, < 0.2 is noise on small samples. "
                     "'reach consequence' metrics follow the views rather than cause them."),
            "correlations": results}


# -- accounts ---------------------------------------------------------------------------------------------
def load_accounts(specs: list[str] | None = None, accounts_dir: str | None = None) -> dict[str, Account]:
    """`specs`: "name=path/to/tiktok-stats.toml" (or a bare path: the folder name is the account name).
    `accounts_dir`: every */tiktok-stats.toml under it becomes an account named after its folder.
    Neither: the tiktok-stats.toml found from the current directory, as account "default"."""
    accounts: dict[str, Account] = {}
    for spec in specs or []:
        name, _, path = spec.rpartition("=") if "=" in spec else ("", "", spec)
        cfg = charger(path)
        accounts[name or cfg.racine.name] = Account(name or cfg.racine.name, cfg)
    if accounts_dir:
        for toml in sorted(Path(accounts_dir).expanduser().glob("*/tiktok-stats.toml")):
            accounts.setdefault(toml.parent.name, Account(toml.parent.name, charger(str(toml))))
    if not accounts:
        accounts["default"] = Account("default", charger(None))
    return accounts
