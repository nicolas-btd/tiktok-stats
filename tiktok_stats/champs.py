"""Champs d'audit tirés d'un relevé insight fusionné : pays (cibles configurables), villes des
États-Unis, sources de trafic, recherches, spectateurs nouveaux/fidèles, âge, temps total, revenus.

Partagé par le relevé (suivi.csv) et la consolidation (stats_completes.csv)."""
import csv
from pathlib import Path


def val(d, *chemin):
    for c in chemin:
        if not isinstance(d, dict):
            return None
        d = d.get(c)
    return d


SOURCES = {  # clé TikTok → colonne
    "For You": "src_pour_toi_pct", "Search": "src_recherche_pct", "Personal Profile": "src_profil_pct",
    "Follow": "src_abonnements_pct", "Sound": "src_son_pct", "Direct Message": "src_messages_pct",
    "Others": "src_autres_pct",
}
AGES = {"18-24": "age_18_24_pct", "25-34": "age_25_34_pct", "35-44": "age_35_44_pct",
        "45-54": "age_45_54_pct", "55+": "age_55_plus_pct"}


def colonnes(pays_cibles):
    cols = []
    for cc in pays_cibles:
        cols += [f"pct_{cc}", f"vues_{cc}"]
    cols += ["pays_complets", "villes_US"]
    cols += list(SOURCES.values())
    cols += ["recherches", "nouveaux_spectateurs_pct", "spectateurs_fideles_pct", "spectateurs_uniques",
             "temps_total_h", *AGES.values(), "femmes_pct", "abonnes_compte", "revenus_video_usd", "privee"]
    return cols


def pct(x, dec=1):
    return round(float(x) * 100, dec) if x is not None else ""


def extraire(d, pays_cibles):
    """Dictionnaire colonne → valeur (nombres bruts, '' si absent)."""
    info = d.get("video_info") or {}
    stats = info.get("statistics") or {}
    vues = int(val(d, "realtime_total_video_views", "value", "value") or stats.get("play_count") or 0)
    r = {}

    pays = val(d, "video_viewer_location_percent_realtime", "value", "country_percent_list") or []
    parts = {p.get("country_name"): float(p.get("country_vv_percent") or 0) for p in pays}
    for cc in pays_cibles:
        if pays:
            r[f"pct_{cc}"] = round(parts.get(cc, 0.0) * 100, 1)
            r[f"vues_{cc}"] = round(vues * parts.get(cc, 0.0))
        else:
            r[f"pct_{cc}"] = r[f"vues_{cc}"] = ""
    r["pays_complets"] = " · ".join(f"{k} {v * 100:.1f}" for k, v in sorted(parts.items(), key=lambda x: -x[1]))
    us = next((p for p in pays if p.get("country_name") == "US"), None)
    villes = (us or {}).get("city_percent_list") or []
    r["villes_US"] = " · ".join(f"{c.get('key')} {float(c.get('value') or 0) * 100:.1f}" for c in villes)

    sources = {s.get("key"): s.get("value") for s in
               (val(d, "video_traffic_source_percent_realtime", "value", "value") or [])}
    for k, col in SOURCES.items():
        r[col] = pct(sources.get(k)) if sources else ""

    termes = val(d, "item_search_terms", "value") or []
    r["recherches"] = " | ".join(f"{t.get('key')} {float(t.get('value') or 0) * 100:.0f}%" for t in termes)
    r["nouveaux_spectateurs_pct"] = pct(val(d, "video_viewer_new_viewer_percent", "value"))
    r["spectateurs_fideles_pct"] = pct(val(d, "video_viewer_return_viewer_percent", "value"))
    r["spectateurs_uniques"] = val(d, "video_uv", "value") or ""
    tt = val(d, "video_total_duration_realtime", "value", "value")
    r["temps_total_h"] = round(float(tt) / 3600, 1) if tt else ""

    ages = {a.get("key"): a.get("value") for a in (val(d, "video_viewer_age_percent_realtime", "value", "value") or [])}
    for k, col in AGES.items():
        r[col] = pct(ages.get(k)) if ages else ""
    sexe = {a.get("key"): a.get("value") for a in (val(d, "video_viewer_gender_percent_realtime", "value", "value") or [])}
    r["femmes_pct"] = pct(sexe.get("female_vv")) if sexe else ""

    r["abonnes_compte"] = val(d, "follower_num", "value") or ""
    total = val(d, "video_rewards_data", "total", "amount")
    r["revenus_video_usd"] = round(float(total), 2) if total is not None else ""
    ps = val(info, "status", "private_status")
    r["privee"] = "" if ps is None else int(bool(ps))
    return r


def ecrire_csv(chemin: Path, colonnes_, lignes, mode_ajout=False):
    """Écrit (ou ajoute) des lignes ; si l'en-tête existant diffère, réécrit le fichier avec le nouvel en-tête
    (les anciennes lignes gardent leurs valeurs, les nouvelles colonnes restent vides)."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    anciennes = []
    if mode_ajout and chemin.exists():
        with chemin.open(encoding="utf-8-sig", newline="") as f:
            lecteur = csv.DictReader(f, delimiter=";")
            if lecteur.fieldnames == colonnes_:
                with chemin.open("a", encoding="utf-8", newline="") as g:
                    w = csv.DictWriter(g, fieldnames=colonnes_, delimiter=";", extrasaction="ignore")
                    w.writerows(lignes)
                return
            anciennes = list(lecteur)
    with chemin.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=colonnes_, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(anciennes + list(lignes))
