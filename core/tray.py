"""System-tray mode: MuseNest runs as a background process.

The dispatcher web page does not have to stay visible: a tray icon (green
"play" badge) keeps the app reachable — click opens the UI, «Выход» stops
the process. Everything here is optional: without pystray/Pillow or without
a display (headless servers, the test sandbox) the app simply keeps its
old console behaviour.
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


def start(port, on_exit=None):
    """Attach the tray icon (detached thread). True on success.

    ``on_exit`` is invoked when the user picks «Выход» — the default app
    wiring uses it to stop the server gracefully.
    """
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

        menu = pystray.Menu(
            pystray.MenuItem("Открыть MuseNest", _open, default=True),
            pystray.MenuItem("Выход", _quit),
        )
        icon = pystray.Icon(
            "MuseNest", _icon_image(),
            title="MuseNest — работает в фоне (http://127.0.0.1:%d)" % port,
            menu=menu,
        )
        icon.run_detached()
        return True
    except Exception as e:
        status.log.warning("Трей недоступен (%s) — обычный режим консоли", e)
        return False
