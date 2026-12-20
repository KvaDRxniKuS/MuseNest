"""System-tray mode: MuseNest runs as a background process.

The dispatcher web page does not have to stay visible: a tray icon (green
"play" badge) keeps the app reachable — click opens the UI, «Перезапустить»
restarts the app (the auto-update restart flow), «Выход» stops the process.
Everything here is optional: without pystray/Pillow or without a display
(headless servers, the test sandbox) the app simply keeps its old console
behaviour.
"""
import os
import threading

from . import status

_HAS_DEPS = None   # memoized import probe


def available():
    """True when pystray + Pillow import cleanly."""
    global _HAS_DEPS
    if _HAS_DEPS is None:
        try:
            import pystray   # noqa: F401
            from PIL import Image   # noqa: F401
            _HAS_DEPS = True
        except Exception:
            _HAS_DEPS = False
    return _HAS_DEPS


def _icon_image():
    """A 64px badge: green disc, white play triangle — no font files needed."""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(29, 185, 84, 255),
              outline=(16, 120, 60, 255), width=2)
    d.polygon([(24, 18), (50, 32), (24, 46)], fill=(255, 255, 255, 255))
    return img


# ---------------------------------------------------------------------------
# «Запуск при старте системы» (Windows): a tiny hidden-run VBS in the user's
# Startup folder launches run.bat, which starts pythonw in the background.
# ---------------------------------------------------------------------------

_STARTUP_VBS = "MuseNest_autostart.vbs"


def _startup_dir():
    base = os.environ.get("APPDATA")
    if not base:
        return None
    return os.path.join(base, "Microsoft", "Windows",
                        "Start Menu", "Programs", "Startup")


def _vbs_path():
    d = _startup_dir()
    return os.path.join(d, _STARTUP_VBS) if d else None


def autostart_enabled():
    p = _vbs_path()
    return bool(p) and os.path.exists(p)


def autostart_enable():
    """Write the hidden-run launcher into the Startup folder."""
    p = _vbs_path()
    if not p:
        return False
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bat = os.path.join(root, "run.bat")
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            # 0 = a fully hidden window; run.bat itself starts pythonw
            f.write('CreateObject("WScript.Shell").Run """%s""", 0, False'
                    % bat)
        return True
    except OSError as e:
        status.log.warning("Не удалось включить автозапуск: %s", e)
        return False


def autostart_disable():
    p = _vbs_path()
    if p and os.path.exists(p):
        try:
            os.remove(p)
            return True
        except OSError as e:
            status.log.warning("Не удалось отключить автозапуск: %s", e)
    return False


_ICON = None   # the live pystray.Icon (for a clean removal on restart)


def restart_from_tray():
    """The «Перезапустить» menu item (0.5.76): the SAME restart flow the
    auto-update uses — the tray icon is removed cleanly (no ghost), then a
    detached helper re-launches start.py on Windows (execv is forbidden
    there — the pythonw quirk), posix execv. Reloads the code/config
    without hunting for the process in Task Manager."""
    status.log.info("Перезапуск MuseNest из трея…")
    try:
        from . import updater as upd_mod
        upd_mod.restart_now()
        return True
    except Exception as e:
        status.log.warning("Не удалось перезапустить из трея: %s", e)
        return False


def stop():
    """Remove the tray icon cleanly (used before a self-update restart):
    no ghost icon is left in the tray for a stray click to hit."""
    global _ICON
    icon, _ICON = _ICON, None
    if icon is not None:
        try:
            icon.stop()
        except Exception:
            pass


def start(port, on_exit=None):
    """Attach the tray icon (detached thread). True on success.

    ``on_exit`` is invoked when the user picks «Выход» — the default app
    wiring uses it to stop the server gracefully.
    """
    global _ICON
    if not available():
        return False
    try:
        import pystray

        def _open(icon=None, item=None):
            import webbrowser
            webbrowser.open("http://127.0.0.1:%d/" % port)

        def _quit(icon=None, item=None):
            status.log.info("Выход из трея — останавливаю MuseNest…")
            if icon:
                try:
                    icon.stop()
                except Exception:
                    pass
            try:
                status.status["stop_requested"] = True
            except Exception:
                pass
            if on_exit:
                try:
                    on_exit()
                except Exception:
                    pass
            threading.Timer(0.7, lambda: os._exit(0)).start()

        def _toggle_autostart(icon=None, item=None):
            if autostart_enabled():
                autostart_disable()
                msg = "Автозапуск выключен"
            else:
                ok = autostart_enable()
                msg = "Автозапуск включён" if ok else "Автозапуск недоступен"
            status.log.info("MuseNest: %s (при старте системы)", msg)
            if icon:
                try:
                    icon.notify(msg, "MuseNest")
                except Exception:
                    pass

        items = [pystray.MenuItem("Открыть MuseNest", _open, default=True)]
        if os.name == "nt":
            items.append(pystray.MenuItem(
                "Запуск при старте системы", _toggle_autostart,
                checked=lambda item: autostart_enabled()))
        items.append(pystray.MenuItem("Перезапустить", lambda icon, item:
                                      restart_from_tray()))
        items.append(pystray.MenuItem("Выход", _quit))
        menu = pystray.Menu(*items)
        icon = pystray.Icon(
            "MuseNest", _icon_image(),
            title="MuseNest — работает в фоне (http://127.0.0.1:%d)" % port,
            menu=menu,
        )
        _ICON = icon
        icon.run_detached()
        return True
    except Exception as e:
        status.log.warning("Трей недоступен (%s) — обычный режим консоли", e)
        return False
