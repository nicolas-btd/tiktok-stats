"""Lance Google Chrome avec le port de débogage (CDP) et un profil dédié."""
import platform
import re
import shutil
import subprocess
import sys
import urllib.request

from .config import Config

CANDIDATS = {
    "Darwin": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
               "/Applications/Chromium.app/Contents/MacOS/Chromium"],
    "Windows": [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"],
}


def trouver_chrome():
    from pathlib import Path
    for c in CANDIDATS.get(platform.system(), []):
        if Path(c).exists():
            return c
    for nom in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        if p := shutil.which(nom):
            return p
    return None


def deja_lance(cfg: Config) -> bool:
    try:
        urllib.request.urlopen(cfg.cdp_url.rstrip("/") + "/json/version", timeout=2)
        return True
    except Exception:
        return False


def user_agent_bureau(exe) -> str:
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20).stdout
    except Exception:
        out = ""
    m = re.search(r"(\d+)\.\d+\.\d+\.\d+", out)
    return ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{m.group(1) if m else '140'}.0.0.0 Safari/537.36")


def lancer(cfg: Config, fond: bool = False):
    if deja_lance(cfg):
        print(f"✅ Chrome répond déjà sur {cfg.cdp_url}")
        return
    exe = trouver_chrome()
    if not exe:
        sys.exit("❌ Google Chrome introuvable.")
    cfg.chrome_profile.mkdir(parents=True, exist_ok=True)
    extra = []
    if fond:
        # aucune fenêtre : macOS ne fait pas changer d'écran ; user agent normal (pas « HeadlessChrome »)
        extra = ["--headless=new", f"--user-agent={user_agent_bureau(exe)}", "--window-size=1300,900"]
    subprocess.Popen([exe, *extra, f"--remote-debugging-port={cfg.cdp_port}",
                      f"--user-data-dir={cfg.chrome_profile}",
                      "https://www.tiktok.com/tiktokstudio/content"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    if fond:
        import time
        for _ in range(60):
            if deja_lance(cfg):
                break
            time.sleep(0.5)
        print(f"🌐 Chrome lancé en arrière-plan sans fenêtre (port {cfg.cdp_port}, profil {cfg.chrome_profile}).")
        return
    print(f"🚀 Chrome lancé (port {cfg.cdp_port}, profil {cfg.chrome_profile}).")
    print("   Connectez-vous à TikTok Studio dans cette fenêtre si ce n'est pas déjà fait.")
