import pytest

from tiktok_stats import data


def test_accounts_found_by_folder(accounts_dir):
    accounts = data.load_accounts(accounts_dir=str(accounts_dir))
    assert sorted(accounts) == ["demo", "other"]


def test_account_by_explicit_spec(accounts_dir):
    accounts = data.load_accounts([f"main={accounts_dir / 'demo' / 'tiktok-stats.toml'}"])
    assert list(accounts) == ["main"]


def test_rows_are_typed_and_dates_iso(account):
    v = account.videos()[1]
    assert isinstance(v["vues"], int) and isinstance(v["taux_likes_pct"], float)
    assert v["date_publication"].count("-") == 2  # DD/MM/YYYY in the file -> ISO


def test_find_by_id_folder_and_topic(account):
    assert account.find("7700000000000000001")["dossier"] == "wonders"
    assert account.find("legends")["video_id"] == "7700000000000000002"
    assert account.find("natural wonders")["dossier"] == "wonders"


def test_find_ambiguous_lists_candidates(account):
    with pytest.raises(LookupError, match="matches"):
        account.find("of every state")


def test_find_unknown(account):
    with pytest.raises(LookupError, match="No video"):
        account.find("volcanoes")


def test_search_sort_and_filters(account):
    r = data.search(account, sort_by="vues", limit=3)
    assert [v["dossier"] for v in r["videos"]] == ["wonders", "legends", "singers"]
    r = data.search(account, text="country", min_views=100000)
    assert [v["dossier"] for v in r["videos"]] == ["cheeses"]
    r = data.search(account, sort_by="retention_3s_pct", descending=False, limit=1)
    assert r["videos"][0]["dossier"] in ("fresh", "famous")


def test_search_unknown_column(account):
    with pytest.raises(ValueError, match="Unknown column"):
        data.search(account, sort_by="nope")


def test_summary(account):
    s = data.summary(account, top=2)
    assert s["videos"] == 11
    assert s["total_views"] == sum(v[2] for v in __import__("conftest").VIDEOS)
    assert [v["dossier"] for v in s["top"]] == ["wonders", "legends"]
    assert s["last_collected"] == "2026-12-17 22:47"


def test_retention_curve(account):
    curve = account.retention_curve("7700000000000000001")
    assert curve[0] == {"second": 0, "viewers_pct": 100.0}
    assert all(a["viewers_pct"] >= b["viewers_pct"] for a, b in zip(curve, curve[1:]))


def test_compare(account):
    r = data.compare(account, ["wonders", "famous"])
    a, b = r["videos"]
    assert a["retention_at"]["10s"] > b["retention_at"]["10s"]
    with pytest.raises(ValueError):
        data.compare(account, ["wonders"])


def test_drivers_ranks_retention_and_tags_reach(account):
    r = data.drivers(account)
    assert r["videos_considered"] == 10  # the fresh video with 0 views is left out
    by = {c["metric"]: c for c in r["correlations"]}
    assert by["retention_3s_pct"]["spearman"] > 0.9
    assert by["retention_3s_pct"]["kind"] == "content signal"
    assert by["spectateurs_abonnes_pct"]["spearman"] < -0.9
    assert by["spectateurs_abonnes_pct"]["kind"] == "reach consequence"
    assert "likes" not in by and "revenus_usd" not in by  # counts scaled by the views are skipped


def test_spearman_ties_and_constant():
    assert data.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1)
    assert data.spearman([1, 1, 2, 2], [4, 3, 2, 1]) < 0
    assert data.spearman([1, 1, 1], [1, 2, 3]) is None


def test_missing_table(tmp_path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "empty" / "tiktok-stats.toml").write_text('data_dir = "."\nconsolidation_dir = "."\n')
    acc = data.load_accounts(accounts_dir=str(tmp_path))["empty"]
    with pytest.raises(FileNotFoundError, match="tiktok-stats tout"):
        acc.videos()


def test_split_pairs():
    assert data.split_pairs("BR 88.8 · US 3.4 · Others 2.8") == [("BR", 88.8), ("US", 3.4), ("Others", 2.8)]
    assert data.split_pairs("BR 89% · New York 2,5") == [("BR", 89.0), ("New York", 2.5)]
    assert data.split_pairs(None) == []


def test_country_breakdown(account):
    r = data.country_breakdown(account, country="pt")
    by = {c["country"]: c for c in r["countries"]}
    assert r["videos_with_country_data"] == 10  # the 0-view video is left out
    assert by["BR"]["videos_led"] == 10 and by["BR"]["views_pct"] > by["PT"]["views_pct"]
    assert abs(sum(c["views_pct"] for c in r["countries"]) - 100) < 0.1
    first = r["videos_by_country_share"][0]
    assert first["country_pct"] == 30.0 and "country" in first["sujet"]
    assert first["country_views"] == round(first["vues"] * 0.3)


def test_country_breakdown_filtered(account):
    r = data.country_breakdown(account, text="state")
    assert r["videos_with_country_data"] == 8
