"""Get Updates: checks the latest GitHub Release and (for the .exe build) installs it."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from version import GITHUB_REPO, VERSION

UA = "DocumentToolkit-Updater"
FROZEN = bool(getattr(sys, "frozen", False))


def _ver(s):
    return tuple(int(x) for x in re.findall(r"\d+", str(s))[:4]) or (0,)


def _get(url, accept="application/vnd.github+json"):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept}), timeout=20)


def check():
    if not GITHUB_REPO:
        raise ValueError("Updates are not configured yet (no GitHub repository set in this build).")
    try:
        with _get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest") as r:
            rel = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ValueError("No release has been published on GitHub yet.")
        raise ValueError(f"GitHub answered with an error ({e.code}). Try again later.")
    except Exception:
        raise ValueError("Could not reach GitHub. Check the internet connection.")
    asset = next(({"name": a["name"], "url": a["browser_download_url"], "size": a.get("size", 0),
                   "digest": a.get("digest") or ""} for a in rel.get("assets", [])
                  if a["name"].lower().endswith(".exe")), None)
    tag = rel.get("tag_name", "")
    return dict(current=VERSION, latest=tag.lstrip("vV"), newer=_ver(tag) > _ver(VERSION),
                notes=(rel.get("body") or "")[:2500], page=rel.get("html_url", ""),
                asset=asset, can_install=FROZEN and asset is not None)


def install():
    """Downloads the new exe and starts a helper that swaps it in once this app has closed."""
    info = check()
    a = info["asset"]
    if not info["newer"]:
        raise ValueError("You already have the latest version.")
    if not (FROZEN and a):
        raise ValueError("Automatic install only works in the packaged .exe. Download it from the release page.")
    if not a["url"].startswith("https://github.com/"):
        raise ValueError("Unexpected download address - update cancelled.")
    d = os.path.join(tempfile.gettempdir(), "DocToolkit-update")  # NOT swept by cleanup
    os.makedirs(d, exist_ok=True)
    new = os.path.join(d, "new.exe")
    h = hashlib.sha256()
    with _get(a["url"], "application/octet-stream") as r, open(new, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
    if a["size"] and os.path.getsize(new) != a["size"]:
        raise ValueError("Download was incomplete - update cancelled.")
    if a["digest"].startswith("sha256:") and a["digest"][7:].lower() != h.hexdigest():
        os.remove(new)
        raise ValueError("Download failed its integrity check - update cancelled.")
    target = sys.executable
    bat = os.path.join(d, "apply.bat")
    open(bat, "w").write(
        "@echo off\r\nset n=0\r\n:retry\r\nmove /Y \"%s\" \"%s\" >nul 2>&1\r\n"
        "if errorlevel 1 (set /a n+=1 & if %%n%% LSS 90 (timeout /t 1 /nobreak >nul & goto retry))\r\n"
        "start \"\" \"%s\"\r\n(goto) 2>nul & rd /s /q \"%s\"\r\n" % (new, target, target, d))
    subprocess.Popen(["cmd", "/c", bat], creationflags=0x00000008 | 0x00000200, close_fds=True)
    return info["latest"]
