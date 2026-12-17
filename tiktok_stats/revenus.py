"""Relevé des revenus (Programme de récompenses pour les créateurs) depuis TikTok Studio > Monétisation.

1. page Monétisation : revenus du compte par jour (60 j) + liste des vidéos monétisées (reward_analytics_per_post) ;
2. page de chaque vidéo (/tiktokstudio/monetization/item/<id>/) : revenus par jour, total, RPM,
   pays des vues admissibles (quvv_country_ratios), temps moyen, sanction.

Sorties (data_dir) : revenus.csv (une ligne par vidéo, dernier relevé), revenus_jours_compte.csv,
revenus_jours_video.csv, et les JSON bruts dans stats_brutes/revenus/.
"""
import asyncio
import csv
import json
import re
from datetime import datetime, timezone

from . import champs
from .config import Config
from .fond import ouvrir_page
from .releve import connecter, lire_videos

M10N_URL = "https://www.tiktok.com/tiktokstudio/monetization"
ITEM_URL = "https://www.tiktok.com/tiktokstudio/monetization/item/{}/"
CONNUS_CRP = {"daily_rewards", "is_punished", "rpm_metadata", "total_rewards"}
CONNUS_RPM = {"average_watch_time_sec", "quvv_country_ratios", "rpm_integer", "watched_full_video_ratio"}


JS_DEFILER = """() => {
    for (const el of document.querySelectorAll('*')) {
        const st = getComputedStyle(el);
        if (el.scrollHeight > el.clientHeight + 40 && /(auto|scroll)/.test(st.overflowY)) el.scrollTop = el.scrollHeight;
    }
    window.scrollTo(0, document.body.scrollHeight);
}"""


def argent(m):
    if not isinstance(m, dict):
        return None
    return round(int(m.get("units") or 0) + int(m.get("nanos") or 0) / 1e9, 2)


def val_devise(m):
    return ((m or {}).get("currency") or {}).get("code", "") if isinstance(m, dict) else ""


def jour_utc(t):
    return datetime.fromtimestamp(int(t), tz=timezone.utc).strftime("%Y-%m-%d")


def colonnes(cfg: Config):
    return (["date_releve", "video_id", "publiee_le", "legende", "duree_s", "vues", "revenus_usd",
             "devise", "rpm_usd", "rpm_affiche", "vues_admissibles_affichees", "usd_1000_vues", "pays_payants"]
            + [f"payant_{cc}_pct" for cc in cfg.pays_cibles]
            + ["temps_moyen_payant_s", "vue_entiere_ratio", "sanctionnee", "jours_payes",
               "premier_jour_usd", "meilleur_jour_usd", "favoris", "partages", "champs_inconnus"])


def ligne_video(cfg: Config, vid, data, info_liste, texte, date_releve):
    crp = data.get("crp_analytics_data") or {}
    rpm = crp.get("rpm_metadata") or {}
    info = data.get("video_analytics_video_info") or info_liste or {}
    total = argent(crp.get("total_rewards"))
    vues = info.get("views")
    quvv = sorted(((q.get("country_code"), float(q.get("ratio") or 0) / 100) for q in
                   rpm.get("quvv_country_ratios") or []), key=lambda x: -x[1])
    jours = [(jour_utc(j["time"]), argent(j.get("money"))) for j in crp.get("daily_rewards") or [] if j.get("time")]
    payes = [m for _, m in jours if m]
    inconnus = {k: v for k, v in crp.items() if k not in CONNUS_CRP}
    inconnus.update({f"rpm.{k}": v for k, v in rpm.items() if k not in CONNUS_RPM})

    m_rpm = re.search(r"RPM\s*\n\s*\$?\s*([\d.,]+)", texte or "")
    m_adm = re.search(r"Vues admissibles\s*\n\s*([\d.,\s KMk]+)\n", texte or "")
    pub = info.get("publish_date_unix_time")
    return {
        "date_releve": date_releve.strftime("%Y-%m-%d %H:%M"),
        "video_id": vid,
        "publiee_le": datetime.fromtimestamp(int(pub)).strftime("%Y-%m-%d %H:%M") if pub else "",
        "legende": (info.get("video_name") or "").replace("\n", " ")[:100],
        "duree_s": info.get("video_duration", ""),
        "vues": vues if vues is not None else "",
        "revenus_usd": total if total is not None else "",  # dans la devise du compte (colonne devise)
        "devise": val_devise(crp.get("total_rewards")),
        "rpm_usd": round(rpm["rpm_integer"] / 100, 2) if rpm.get("rpm_integer") is not None else "",
        "rpm_affiche": m_rpm.group(1).replace(",", ".") if m_rpm else "",
        "vues_admissibles_affichees": m_adm.group(1).strip() if m_adm else "",
        "usd_1000_vues": round(total / vues * 1000, 4) if total is not None and vues else "",
        "pays_payants": " · ".join(f"{k} {v:.1f}" for k, v in quvv),
        **{f"payant_{cc}_pct": next((v for k, v in quvv if k == cc), 0.0 if quvv else "")
           for cc in cfg.pays_cibles},
        "temps_moyen_payant_s": rpm.get("average_watch_time_sec", ""),
        "vue_entiere_ratio": rpm.get("watched_full_video_ratio", ""),
        "sanctionnee": int(bool(crp.get("is_punished"))) if "is_punished" in crp else "",
        "jours_payes": len(payes),
        "premier_jour_usd": payes[0] if payes else "",
        "meilleur_jour_usd": max(payes) if payes else "",
        "favoris": info.get("saves", ""),
        "partages": info.get("shares", ""),
        "champs_inconnus": json.dumps(inconnus, ensure_ascii=False) if inconnus else "",
    }, jours


def fusion_jours(chemin, cles, nouvelles):
    """Fusionne des lignes {clés…, usd} dans un CSV (la nouvelle valeur remplace l'ancienne)."""
    table = {}
    if chemin.exists():
        with chemin.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f, delimiter=";"):
                table[tuple(r[c] for c in cles)] = r
    for r in nouvelles:
        table[tuple(str(r[c]) for c in cles)] = r
    champs.ecrire_csv(chemin, cles + ["usd"], [table[k] for k in sorted(table)])


async def principal(cfg: Config, ids, limite):
    from playwright.async_api import async_playwright
    dossier = cfg.brutes / "revenus"
    dossier.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        nav = await connecter(p, cfg)
        page = await ouvrir_page(nav)
        lot = []

        async def on_resp(r):
            if "m10n_center" not in r.url:
                return
            try:
                lot.append({"url": r.url, "data": await r.json()})
            except Exception:
                pass

        page.on("response", on_resp)
        print("💰 Page Monétisation…")
        await page.goto(M10N_URL, wait_until="commit", timeout=45000)
        for _ in range(40):
            await page.wait_for_timeout(500)
            if any("reward_analytics_per_post" in r["url"] for r in lot):
                break
        await page.wait_for_timeout(2000)
        # la liste complète se charge sur la page d'une vidéo (colonne de gauche) en la faisant défiler
        premiere = next((str(v.get("video_id_str")) for r in lot if "reward_analytics_per_post" in r["url"]
                         for v in r["data"].get("video_analytics_video_list") or []), None)
        if premiere and not ids:
            await page.goto(ITEM_URL.format(premiere), wait_until="commit", timeout=30000)
            await page.wait_for_timeout(5000)
            calme = 0
            for _ in range(80):
                n = len(lot)
                await page.evaluate(JS_DEFILER)
                await page.wait_for_timeout(1500)
                pages = [r["data"] for r in lot if "reward_analytics_per_post" in r["url"]
                         and r["data"].get("video_analytics_video_list")]
                if pages and not pages[-1].get("has_more"):
                    break
                calme = calme + 1 if len(lot) == n else 0
                if calme >= 4:
                    print("   ⚠️ la liste ne se charge plus (has_more encore vrai)")
                    break

        maintenant = datetime.now()
        compte = [r for r in lot if "reward_analytics" in r["url"] and r["data"].get("status_code") == 0]
        (dossier / f"_compte_{maintenant:%Y-%m-%d_%Hh%M}.json").write_text(json.dumps(compte, ensure_ascii=False))

        liste = {}
        for r in compte:
            for v in r["data"].get("video_analytics_video_list") or []:
                liste[str(v.get("video_id_str") or v.get("video_id"))] = v
        jours_compte = []
        for r in compte:
            for j in r["data"].get("daily_estimated_income") or []:
                jours_compte.append({"jour": jour_utc(j["time"]), "usd": argent(j.get("money"))})
        for r in [r for r in compte if "seven_d_income" in r["data"]][:1]:
            for k in ("seven_d_income", "thirty_d_income", "sixty_d_income"):
                if k in r["data"]:
                    print(f"   {k.split('_')[0]:>6} j : {r['data'][k].get('formatted')}")
        if jours_compte:
            fusion_jours(cfg.data_dir / "revenus_jours_compte.csv", ["jour"], jours_compte)
        print(f"   {len(liste)} vidéos dans « Récompenses par publication »")

        cibles = list(ids) or list(liste)
        if not ids and not liste:
            cibles = [v for v, _ in lire_videos(cfg)]
        if limite:
            cibles = cibles[:limite]

        lignes, jours_video = [], []
        for i, vid in enumerate(cibles, 1):
            n = len(lot)
            data = None
            try:
                await page.goto(ITEM_URL.format(vid), wait_until="commit", timeout=30000)
                for _ in range(40):
                    await page.wait_for_timeout(500)
                    for r in lot[n:]:
                        if "video_reward_analytics" in r["url"] and f"video_id={vid}" in r["url"]:
                            data = r["data"]
                    if data is not None:
                        break
                await page.wait_for_timeout(1200)
                texte = await page.evaluate("() => document.body.innerText")
            except Exception as e:
                print(f"   ⚠️ {vid} : {e.__class__.__name__}")
                texte = ""
            if not data or data.get("status_code") != 0:
                print(f"   ⏭️ {i}/{len(cibles)} {vid} : pas de données de récompense")
                continue
            ts = datetime.now()
            (dossier / f"{vid}_{ts:%Y-%m-%d_%Hh%M}.json").write_text(
                json.dumps({**data, "_texte_page": texte}, ensure_ascii=False))
            ligne, jours = ligne_video(cfg, vid, data, liste.get(vid), texte, ts)
            # écrit au fur et à mesure : un relevé interrompu garde ce qui est déjà fait
            enregistrer(cfg, [ligne], [{"video_id": vid, "jour": j, "usd": m} for j, m in jours])
            lignes.append(ligne)
            print(f"   ✅ {i}/{len(cibles)} {ligne['revenus_usd']:>7} $ | RPM {ligne['rpm_affiche'] or ligne['rpm_usd']} "
                  f"| payants {ligne['pays_payants'] or '?'} | {ligne['legende'][:45]}"
                  + (f"\n      🆕 champs inconnus : {ligne['champs_inconnus'][:200]}" if ligne["champs_inconnus"] else ""))
            await page.wait_for_timeout(1500)
        await page.close()

    if lignes:
        print(f"\n✅ {cfg.revenus} ({len(lignes)} vidéos relevées) + revenus_jours_video.csv + revenus_jours_compte.csv")


def enregistrer(cfg: Config, lignes, jours_video):
    """Fusionne des lignes dans revenus.csv (une ligne par vidéo, la plus récente) et revenus_jours_video.csv."""
    if jours_video:
        fusion_jours(cfg.data_dir / "revenus_jours_video.csv", ["video_id", "jour"], jours_video)
    if not lignes:
        return 0
    existant = {}
    if cfg.revenus.exists():
        with cfg.revenus.open(encoding="utf-8-sig") as f:
            existant = {r["video_id"]: r for r in csv.DictReader(f, delimiter=";")}
    for l in lignes:
        existant[l["video_id"]] = l
    tri = sorted(existant.values(), key=lambda r: r.get("publiee_le") or "", reverse=True)
    champs.ecrire_csv(cfg.revenus, colonnes(cfg), tri)
    return len(tri)


def hors_ligne(cfg: Config):
    """Reconstruit revenus.csv / revenus_jours_video.csv depuis les JSON bruts de stats_brutes/revenus/."""
    dossier = cfg.brutes / "revenus"
    liste = {}
    for f in sorted(dossier.glob("_compte_*.json")):
        for r in json.loads(f.read_text()):
            for v in r["data"].get("video_analytics_video_list") or []:
                liste[str(v.get("video_id_str") or v.get("video_id"))] = v
    derniers = {}
    for f in sorted(dossier.glob("[0-9]*.json")):
        derniers[f.name.split("_")[0]] = f  # noms horodatés : le dernier trié est le plus récent
    lignes, jours_video = [], []
    for vid, f in derniers.items():
        data = json.loads(f.read_text())
        texte = data.pop("_texte_page", "")
        ts = datetime.strptime(f.stem.split("_", 1)[1], "%Y-%m-%d_%Hh%M")
        ligne, jours = ligne_video(cfg, vid, data, liste.get(vid), texte, ts)
        lignes.append(ligne)
        jours_video += [{"video_id": vid, "jour": j, "usd": m} for j, m in jours]
    n = enregistrer(cfg, lignes, jours_video)
    print(f"✅ {cfg.revenus} reconstruit depuis {len(derniers)} relevés bruts ({n} vidéos)")


def lancer(cfg: Config, ids=(), limite=None, hors_ligne_seul=False):
    if hors_ligne_seul:
        return hors_ligne(cfg)
    asyncio.run(principal(cfg, ids, limite))
