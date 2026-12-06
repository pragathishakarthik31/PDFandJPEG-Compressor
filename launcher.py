"""Starts the toolkit in a private browser window and removes every trace on exit."""
import atexit
import ctypes
import glob
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

PREFIX = "DocToolkit_"
REAL_TMP = tempfile.gettempdir()
if getattr(sys, "frozen", False):          # windowed exe has no console
    for n in ("stdout", "stderr"):
        if getattr(sys, n) is None:
            setattr(sys, n, open(os.devnull, "w"))


def _alive(pid):
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return code.value == 259


def sweep_leftovers():
    """Remove folders of earlier runs that were killed before they could clean up."""
    for d in glob.glob(os.path.join(REAL_TMP, PREFIX + "*")):
        try:
            pid = int(open(os.path.join(d, "pid")).read())
        except Exception:
            pid = 0
        if not pid or not _alive(pid):
            shutil.rmtree(d, ignore_errors=True)


def clear_clipboard():
    try:
        u = ctypes.windll.user32
        for _ in range(10):
            if u.OpenClipboard(None):
                u.EmptyClipboard()
                u.CloseClipboard()
                return
            time.sleep(0.1)
    except Exception:
        pass


def find_browser():
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
        b = os.environ.get(env)
        if not b:
            continue
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            p = os.path.join(b, rel)
            if os.path.exists(p):
                return p
    return None


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    sweep_leftovers()
    base = tempfile.mkdtemp(prefix=PREFIX)
    open(os.path.join(base, "pid"), "w").write(str(os.getpid()))
    work, profile = os.path.join(base, "work"), os.path.join(base, "browser")
    os.makedirs(work)
    tempfile.tempdir = work                       # every temp file the app makes lands here

    import app as appmod
    from werkzeug.serving import make_server
    port = free_port()
    server = make_server("127.0.0.1", port, appmod.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"

    proc, exe = None, find_browser()
    if exe:
        proc = subprocess.Popen([exe, f"--user-data-dir={profile}", f"--app={url}", "--no-first-run",
                                 "--no-default-browser-check", "--disable-sync", "--disable-extensions",
                                 "--window-size=1280,860"])
    else:
        import webbrowser
        webbrowser.open(url)

    done = threading.Event()

    def shutdown():
        if done.is_set():
            return
        done.set()
        appmod.SESS.clear()
        if proc and proc.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        try:
            server.shutdown()
        except Exception:
            pass
        clear_clipboard()
        for _ in range(15):                       # browser may still be releasing files
            shutil.rmtree(base, ignore_errors=True)
            if not os.path.exists(base):
                break
            time.sleep(0.4)
        clear_clipboard()

    atexit.register(shutdown)

    def watchdog():
        h = appmod.HEART
        while not done.is_set():
            time.sleep(1)
            now = time.time()
            if (proc and proc.poll() is not None) or appmod.QUIT.is_set() \
                    or (h["bye"] and now - h["bye"] > 4) or now - h["last"] > 180:
                break
        shutdown()
        os._exit(0)
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        shutdown()


if __name__ == "__main__":
    main()
