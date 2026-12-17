"""Ouverture d'onglets SANS changer d'écran (macOS bascule sur l'écran de Chrome à chaque nouvelle fenêtre).

- Chrome headless ou avec une fenêtre → nouvel onglet en arrière-plan ;
- Chrome lancé sans fenêtre (--no-startup-window) → nouvelle fenêtre créée directement réduite.
Ne jamais utiliser page.bring_to_front() ni context.new_page() sur un Chrome visible.
"""
import uuid


async def ouvrir_page(nav):
    """Renvoie une page Playwright ouverte en arrière-plan dans le premier contexte du navigateur."""
    ctx = nav.contexts[0]
    marque = f"about:blank#tiktok-stats-{uuid.uuid4().hex[:8]}"
    cdp = await nav.new_browser_cdp_session()
    try:
        cibles = (await cdp.send("Target.getTargets"))["targetInfos"]
        if any(t["type"] == "page" for t in cibles):
            await cdp.send("Target.createTarget", {"url": marque, "background": True})
        else:
            try:
                await cdp.send("Target.createTarget", {"url": marque, "newWindow": True, "background": True,
                                                       "windowState": "minimized"})
            except Exception:
                r = await cdp.send("Target.createTarget", {"url": marque, "newWindow": True, "background": True})
                try:
                    w = await cdp.send("Browser.getWindowForTarget", {"targetId": r["targetId"]})
                    await cdp.send("Browser.setWindowBounds", {"windowId": w["windowId"],
                                                               "bounds": {"windowState": "minimized"}})
                except Exception:
                    pass
    finally:
        await cdp.detach()
    for _ in range(50):
        for pg in ctx.pages:
            if pg.url == marque:
                return pg
        try:
            pg = await ctx.wait_for_event("page", timeout=200)
            if pg.url == marque:
                return pg
        except Exception:
            pass
    raise RuntimeError("onglet en arrière-plan introuvable")
