"""A small fake account (consolidated table + raw insight snapshots), built fresh for every test.

No real account data in the repository: the numbers are invented but have the shape tiktok-stats writes.
"""
import csv
import json
from datetime import date, timedelta

import pytest

COLUMNS = ["dossier", "video_id", "date_publication", "heure_publication", "sujet", "duree_s", "vues", "likes",
           "taux_likes_pct", "taux_partages_pct", "taux_commentaires_pct", "nouveaux_abonnes", "retention_3s_pct",
           "retention_10s_pct", "temps_moyen_s", "vue_entiere_pct", "hommes_pct", "femmes_pct",
           "spectateurs_abonnes_pct", "pays_principaux", "pays_complets", "pays_payants", "villes_US", "revenus_usd",
           "rpm_usd", "legende"]

# (folder, topic, views, 3 s retention): retention and views go together, followers share goes the other way
VIDEOS = [
    ("cheeses", "The cheeses of every country", 240000, 63),
    ("wonders", "The natural wonders of every state", 1400000, 66),
    ("legends", "The legends of every state", 620000, 61),
    ("singers", "The singers of every state", 590000, 60),
    ("breads", "The breads of every country", 37000, 55),
    ("teams", "The football teams of every state", 150000, 58),
    ("brands", "The brands of every state", 99000, 57),
    ("cities", "The cities of every state", 21000, 52),
    ("beaches", "The beaches of every state", 17000, 51),
    ("famous", "The most famous person of every state", 4900, 47),
]


def make_account(root, name="demo", today=None):
    today = today or date.today()
    d = root / name
    (d / "stats_brutes").mkdir(parents=True)
    (d / "tiktok-stats.toml").write_text(
        'videos_dir = "videos"\ndata_dir = "."\nconsolidation_dir = "."\n'
        f'titre_consolidation = "Demo account {name}"\ncdp_url = "http://127.0.0.1:9599"\n', encoding="utf-8")
    rows = []
    for i, (folder, topic, views, r3) in enumerate(VIDEOS):
        vid = str(7700000000000000000 + i)
        published = today - timedelta(days=30 - 2 * i)
        rows.append({
            "dossier": folder, "video_id": vid, "date_publication": published.strftime("%d/%m/%Y"),
            "heure_publication": "19h00", "sujet": topic, "duree_s": "64.5", "vues": str(views),
            "likes": str(views // 20), "taux_likes_pct": "5.0", "taux_partages_pct": f"{0.1 + r3 / 100:.2f}",
            "taux_commentaires_pct": "0.2", "nouveaux_abonnes": str(views // 300), "retention_3s_pct": str(r3),
            "retention_10s_pct": str(r3 - 15), "temps_moyen_s": f"{r3 / 3:.1f}", "vue_entiere_pct": str(r3 - 40),
            "hommes_pct": "55", "femmes_pct": "45", "spectateurs_abonnes_pct": f"{20 - r3 / 5:.1f}",
            # "country" topics travel to Portugal, "state" topics stay in Brazil
            "pays_principaux": "BR 60% · PT 30%" if "country" in topic else "BR 95% · PT 1%",
            "pays_complets": "BR 60.0 · PT 30.0 · Others 10.0" if "country" in topic else "BR 95.0 · PT 1.0 · Others 4.0",
            "pays_payants": "US 70 · BR 30" if i == 1 else "", "villes_US": "Miami 40.0 · Autre 60.0" if i == 1 else "",
            "revenus_usd": f"{views / 20000:.2f}", "rpm_usd": "0.05", "legende": f"{topic} #map #fyp",
        })
        # raw snapshot: the insight responses tiktok-stats saves, with a retention curve
        curve = [{"timestamp": str(s * 1000), "value": round(max(0.05, 1 - s * (1 - r3 / 100) / 3 * 0.5), 3)}
                 for s in range(0, 61)]
        raw = [{"url": "https://www.tiktok.com/aweme/v2/data/insight/?type=retention",
                "data": {"video_retention_rate_realtime": {"value": {"list": curve}}}}]
        (d / "stats_brutes" / f"{vid}_2026-12-17_22h47.json").write_text(json.dumps(raw))
    # a video just published: no views yet, must not weigh on the statistics
    rows.append({**rows[0], "dossier": "fresh", "video_id": "7799999999999999999", "sujet": "Brand new video",
                 "date_publication": today.strftime("%d/%m/%Y"), "vues": "0", "legende": "Brand new video"})
    with (d / "stats_completes.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, delimiter=";")
        w.writeheader()
        w.writerows(rows)
    return d


@pytest.fixture
def accounts_dir(tmp_path):
    make_account(tmp_path, "demo")
    make_account(tmp_path, "other")
    return tmp_path


@pytest.fixture
def account(accounts_dir):
    from tiktok_stats import data
    return data.load_accounts(accounts_dir=str(accounts_dir))["demo"]
