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
    "hommes_pct", "femmes_pct", "revenus_usd", "rpm_usd",
]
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
