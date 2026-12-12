"""Track verifier (0.5.63): does the FILE match what the library row
promises — «исключить возможность оставления записи концерта вместо
оригинального трека».

A downloaded file is TAGGED from the METADATA (core/tags.py writes the
expected artist/title), so a podcast episode or a concert recording looks
perfect everywhere except the sound. The verifier checks what tags can't
lie about:

1. readability — mutagen must open it (garbage/truncated files fail);
2. duration — the audio length against the metadata duration_ms (>=90 s
   off = not the song; metadata promising 20+ minutes = non-music itself);
3. ID3 tags — artist/title must match the row (0.5.22: artist lives in
   metadata, not in the filename).

VERSIONED STAMPS: a file that passes gets an ID3 COMM frame
(MuseNest-Verifier: v<N>) AND a tree mark (trk["verified"]["v"] = N).
When VERIFIER_VERSION grows (new/stricter rules), stamped files no longer
match the current version and are re-verified automatically on the next
«Сверить файлы» — «если верификатор обновился — перепроверяем». The file
stamp survives library rebuilds and folder imports; the tree mark makes
the cheap skip possible without opening every file.
"""
import os
import re

VERIFIER_VERSION = 1

# Same content thresholds as the repair stage 4 (0.5.59) — the verifier is
# the generalized system behind that one-off audit. Deviation cap per the
# user's rule (0.5.64): a library file may be at most 30 s off the metadata
# duration — 90 s was half of a 3-minute song.
CONTENT_MISMATCH_SEC = 30.0
CONTENT_MAX_METADATA_SEC = 1200.0
# Below this the metadata gives no confident expectation: only the tags
# are checked (and the file is still stamped — nothing better to compare).
MIN_CONFIDENT_SEC = 30.0

STAMP_DESC = "MuseNest-Verifier"

_HAVE_MUTAGEN = True
try:
    from mutagen import File as _mutagen_file
    from mutagen.id3 import ID3, COMM
except ImportError:   # pragma: no cover - mutagen ships in requirements
    _HAVE_MUTAGEN = False

_BRACKETS_RE = re.compile(r"\(.*?\)|\[.*?\]")


def _norm(text):
    """Comparison form: lowercase, qualifier brackets stripped, squeezed."""
    t = _BRACKETS_RE.sub(" ", str(text or ""))
    return re.sub(r"\s+", " ", t).strip().lower()


def read_stamp(filepath):
    """The verifier version that last approved this file; None when absent
    or unreadable (an unstamped/foreign file re-verifies)."""
    if not _HAVE_MUTAGEN or not filepath or not os.path.exists(filepath):
        return None
    try:
        tags = ID3(filepath)
    except Exception:
        return None
    for frame in tags.getall("COMM"):
        if str(getattr(frame, "desc", "")) == STAMP_DESC:
            m = re.search(r"\d+", str(getattr(frame, "text", "")))
            return int(m.group(0)) if m else None
    return None


def write_stamp(filepath, version=None):
    """Add/replace the verifier COMM frame, preserving every other tag.
    Failures are silent (the tree mark is the fallback record). The
    version resolves at CALL time (a patched VERIFIER_VERSION — tests,
    future overrides — must be honoured)."""
    if version is None:
        version = VERIFIER_VERSION
    if not _HAVE_MUTAGEN:
        return False
    try:
        try:
            tags = ID3(filepath)
        except Exception:
            return False
        # mutagen's keyed delall needs the quoted description syntax
        # (COMM:'MuseNest-Verifier') — the bare form does not match.
        for frame in list(tags.getall("COMM")):
            if getattr(frame, "desc", "") == STAMP_DESC:
                tags.delall("COMM:'%s'" % STAMP_DESC)
        tags.add(COMM(encoding=3, lang="eng", desc=STAMP_DESC,
                      text="v%d" % version))
        tags.save(filepath)
        return True
    except Exception:
        return False


def _tag_matches(frame_value, expected):
    got = _norm(frame_value)
    exp = _norm(expected)
    if not exp:
        return True          # nothing expected — nothing to contradict
    if not got:
        return None          # tags absent — inconclusive, not a lie
    return exp in got or got in exp


def verify_file(filepath, expected_duration_ms, track_name, artist_name):
    """Full verdict: ``{"ok": bool, "code": str, "detail": str,
    "duration": float|None, "verifier": VERIFIER_VERSION}``.

    ``code`` is the machine reason (unreadable / missing / metadata /
    duration / tags); ``detail`` is the human-readable line for the
    replacement log («логи замены верификатором с указанием причины»)."""
    verdict = {"ok": False, "code": "missing", "detail": "", "duration": None,
               "verifier": VERIFIER_VERSION}
    if not filepath or not os.path.exists(filepath):
        verdict["detail"] = "файл отсутствует на диске: %s" % filepath
        return verdict
    if os.path.getsize(filepath) <= 0:
        verdict["code"] = "unreadable"
        verdict["detail"] = "файл пустой (0 байт): %s" % filepath
        return verdict

    from . import library as lib_mod
    actual = lib_mod._audio_duration_seconds(filepath)
    verdict["duration"] = actual
    if actual is None:
        verdict["code"] = "unreadable"
        verdict["detail"] = ("файл не читается как аудио (битый или "
                             "не аудио вовсе): %s") % filepath
        return verdict

    expected_s = (expected_duration_ms or 0) / 1000.0
    if expected_s >= CONTENT_MAX_METADATA_SEC:
        # The METADATA itself promises a podcast-length «track».
        verdict["code"] = "metadata"
        verdict["detail"] = (
            "в метаданных «длительность» %d с (дольше 20 минут) — это не "
            "трек, а эпизод подкаста/книги из источника") % round(expected_s)
        return verdict

    if expected_s >= MIN_CONFIDENT_SEC and \
            abs(actual - expected_s) > CONTENT_MISMATCH_SEC:
        # Concert recordings and podcast episodes: hours vs minutes.
        # «не больше 30 с» — exactly 30 is allowed, 31 is not.
        verdict["code"] = "duration"
        verdict["detail"] = (
            "аудио %.0f с против метаданных %.0f с — расхождение %.0f с "
            "превышает допуск %d с (концерт/подкаст/перезаливка)") \
            % (actual, expected_s, abs(actual - expected_s),
               int(CONTENT_MISMATCH_SEC))
        return verdict

    # ID3 sanity: the tags must agree with the row (our own tagger wrote
    # them; a mismatch means foreign content or a mangled file).
    if _HAVE_MUTAGEN:
        try:
            tags = ID3(filepath)
            got_artist = str(tags.get("TPE1") or "")
            got_title = str(tags.get("TIT2") or "")
        except Exception:
            got_artist, got_title = None, None
        if got_artist is not None and got_title is not None:
            art_ok = _tag_matches(got_artist, artist_name)
            title_ok = _tag_matches(got_title, track_name)
            if art_ok is False or title_ok is False:
                verdict["code"] = "tags"
                if art_ok is False:
                    verdict["detail"] = ("тег «исполнитель» в файле = «%s», "
                                         "ожидался «%s»") \
                        % (got_artist.strip() or "(пусто)", artist_name)
                else:
                    verdict["detail"] = ("тег «название» в файле = «%s», "
                                         "ожидалось «%s»") \
                        % (got_title.strip() or "(пусто)", track_name)
                return verdict

    # NOTE: qualifier checks on the NAME are not the verifier's business —
    # they self-exempt the track's own words, and the stop-list stage of
    # repair_library_files handles row names. The verifier checks what tags
    # cannot lie about: readability, duration, tag-vs-row agreement.

    verdict["ok"] = True
    return verdict
