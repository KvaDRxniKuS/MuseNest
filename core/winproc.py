"""Console-window suppression for child processes on Windows.

Under pythonw (a GUI-subsystem process — how run.bat starts MuseNest) any
spawn of a CONSOLE-subsystem binary (netstat, taskkill, pip, ffmpeg…) makes
Windows create a NEW console window for the child — a black frame flashing
for a split second («скрытое обновление открывает командную строку»).

suppress_console_windows() monkey-patches subprocess.Popen ONCE at app
boot, so EVERY child spawned by this process — ours (netstat/taskkill/pip/
ffmpeg) and yt-dlp's internal ffmpeg calls — is created without a console
window. A child that explicitly passes creationflags (e.g. the updater's
DETACHED_PROCESS helper) is left untouched; harmless under python.exe too
(the child simply shares the existing console).
"""
import os
import subprocess

CREATE_NO_WINDOW = 0x08000000

_patched = False


def suppress_console_windows():
    """Patch subprocess.Popen to create children without console windows.

    Idempotent; no-op on non-Windows (there is no console-window concept to
    suppress). True when the patch was applied by this call."""
    global _patched
    if _patched or os.name != "nt":
        return False
    orig = subprocess.Popen

    def popen(*args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = CREATE_NO_WINDOW
        return orig(*args, **kwargs)

    subprocess.Popen = popen
    _patched = True
    return True
