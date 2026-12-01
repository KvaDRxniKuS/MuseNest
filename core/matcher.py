import re

from . import qualifiers
from . import status

_CLEAN_RE = re.compile(r"\(.*?\)|\[.*?\]")


def _clean(name):
    return _CLEAN_RE.sub(" ", str(name)).lower()


def rank_matches(results, spotify_duration_ms, track_name, artist_name,
                 blacklist, tolerance_sec, fallback, album_name=None):
    """All plausible candidates, best first: ``(pool, err_code)``.

    Same rules as :func:`find_best_match` (blacklist, name-match pool,
    duration proximity, fallback) — but the whole ordered pool comes back,
    so the downloader can fall through to the next candidate when YouTube
    refuses the first ("This video is not available" etc.).

    Qualifier pairing: the expected performance families come from the
    track's own name + album («Акустика» album => acoustic expected), so an
    acoustic track prefers the acoustic upload and a studio track prefers
    the studio one — penalty counts BOTH directions (extra and missing
    families), then duration decides inside the same penalty class.
    """
    if not results:
        return [], "ERR-1"

    sp_sec = (spotify_duration_ms or 0) / 1000.0
    blacklist_l = [b.lower().strip() for b in (blacklist or []) if b and b.strip()]

    # Block if original track name contains any blacklisted word
    track_name_l = (track_name or "").lower()
    if any(b in track_name_l for b in blacklist_l):
        return [], "ERR-3"

    expected = qualifiers.expected_families(track_name, album_name, artist_name)
    candidates = []
    dropped = 0
    for r in results:
        title = r.get("title") or ""
        title_l = title.lower()
        if any(b in title_l for b in blacklist_l):
            continue
        # Vocal-stripped uploads (karaoke/минус/instrumental) never download.
        info = qualifiers.analyze(title, track_name, artist_name, album_name)
        if info["drop"]:
            dropped += 1
            continue
        r = dict(r)
        r["_penalty"] = qualifiers.penalty(info["families"], expected)
        candidates.append(r)
    if dropped:
        status.log.debug("Matcher: %d vocal-stripped candidates dropped", dropped)

    if not candidates:
        return [], "ERR-3"  # All blacklisted - never bypass blacklist!

    track_l = _clean(track_name)
    name_matches = [
        r for r in candidates
        if track_l and track_l in (r.get("title") or "").lower()
    ]
    pool = name_matches if name_matches else candidates

    have_dur = sp_sec > 0 and any((r.get("duration") or 0) > 0 for r in pool)
    if not have_dur:
        pool = sorted(pool, key=lambda r: r["_penalty"])   # stable: ties keep search order
        return pool, None

    def _diff(r):
        return abs((r.get("duration") or 0) - sp_sec)

    pool = sorted(pool, key=lambda r: (r["_penalty"], _diff(r)))
    if _diff(pool[0]) <= tolerance_sec or fallback:
        return pool, None
    return [], "ERR-2"  # Duration mismatch


def find_best_match(results, spotify_duration_ms, track_name, artist_name,
                    blacklist, tolerance_sec, fallback, album_name=None):
    pool, err = rank_matches(results, spotify_duration_ms, track_name,
                             artist_name, blacklist, tolerance_sec, fallback,
                             album_name=album_name)
    return (pool[0] if pool else None), err

