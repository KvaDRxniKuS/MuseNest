"""Find a usable ffmpeg binary — one resolver for every consumer (0.5.83).

«ffmpeg не найден — конвертация в mp3 не сработает»: shutil.which alone
misses three perfectly good installs — an explicit path in config.json,
a portable ffmpeg(.exe) dropped next to the app (the usual Windows way),
and the pip-bundled binary (imageio-ffmpeg). The resolver tries, in order:

  1. cfg «ffmpeg_path» — file or directory from config.json (explicit
     wins over everything, so a broken-PATH machine can be fixed by hand);
  2. PATH via shutil.which;
  3. portable: ffmpeg(.exe) next to the app folder or in ./bin;
  4. the imageio-ffmpeg bundled binary (imported lazily — the package is
     optional, its absence is not an error).

Returns the binary path or None. Callers show an actionable message when
None: install ffmpeg (winget install Gyan.FFmpeg), drop ffmpeg.exe next
to app.py, set «ffmpeg_path» in config.json, or pip install imageio-ffmpeg.
"""
import glob as _glob
import os
import shutil

# The app folder = the repo root (core/ lives right under it).
_APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resolve_ffmpeg(cfg=None, base_dir=None):
    """Return a usable ffmpeg binary path, or None when none can be found."""
    cands = []

    # 1. explicit config path (file or directory)
    fp = ""
    if isinstance(cfg, dict):
        fp = str(cfg.get("ffmpeg_path") or "").strip()
    if fp:
        if os.path.isdir(fp):
            for nm in ("ffmpeg.exe", "ffmpeg"):
                p = os.path.join(fp, nm)
                if os.path.isfile(p):
                    cands.append(p)
        elif os.path.isfile(fp):
            cands.append(fp)

    # 2. PATH
    w = shutil.which("ffmpeg")
    if w:
        cands.append(w)

    # 3. portable next to the app / in ./bin
    base = base_dir or _APP_DIR
    for rel in ("ffmpeg.exe", "ffmpeg",
                os.path.join("bin", "ffmpeg.exe"),
                os.path.join("bin", "ffmpeg")):
        p = os.path.join(base, rel)
        if os.path.isfile(p):
            cands.append(p)

    # 3b. winget portable installs (0.5.85): `winget install ffmpeg` drops
    # a symlink into %LOCALAPPDATA%\Microsoft\WinGet\Links and unpacks
    # the Gyan build under ...\WinGet\Packages\Gyan.FFmpeg*. That Links
    # dir only reaches the PATH of processes started AFTER the install —
    # MuseNest running since before (tray autostart) kept the old PATH
    # and shutil.which failed while ffmpeg WAS installed. Look there
    # directly.
    lad = os.environ.get("LOCALAPPDATA") or ""
    if lad:
        for nm in ("ffmpeg.exe", "ffmpeg"):
            p = os.path.join(lad, "Microsoft", "WinGet", "Links", nm)
            if os.path.isfile(p):
                cands.append(p)
        pkgs = os.path.join(lad, "Microsoft", "WinGet", "Packages")
        try:
            for pat in (os.path.join(pkgs, "Gyan.FFmpeg*", "*", "bin",
                                    "ffmpeg.exe"),
                        os.path.join(pkgs, "Gyan.FFmpeg*", "*", "bin",
                                    "ffmpeg")):
                cands.extend(sorted(g for g in _glob.glob(pat)
                                    if os.path.isfile(g)))
        except Exception:
            pass

    # 4. the pip-bundled binary (optional dependency, lazy import)
    try:
        import imageio_ffmpeg
        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.isfile(p):
            cands.append(p)
    except Exception:
        pass

    return cands[0] if cands else None


def missing_message():
    """Human advice for the «not found» case — the same words everywhere."""
    return ("ffmpeg не найден — конвертация в mp3 не сработает. Варианты: "
            "установите ffmpeg и ПЕРЕЗАПУСТИТЕ приложение (после winget "
            "install новый PATH видят только новые процессы), положите "
            "ffmpeg.exe рядом с app.py или в bin/, укажите путь в "
            "config.json («ffmpeg_path»), либо выполните "
            "pip install imageio-ffmpeg.")
