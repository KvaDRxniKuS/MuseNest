import re

from . import qualifiers
from . import status

_CLEAN_RE = re.compile(r"\(.*?\)|\[.*?\]")


def _clean(name):
    return _CLEAN_RE.sub(" ", str(name)).lower()


def _word_tokens(text):
    """Lowercase word tokens; 1-char tokens survive only as digits («№1»)."""
    return [w for w in re.split(r"[^\w]+", str(text or "").lower(),
                                flags=re.UNICODE)
            if w and (len(w) > 1 or w.isdigit())]


def _overlap_tier(title, track_clean, track_tokens, artist_clean,
                  artist_tokens):
    """0 = track + artist, 1 = track only, 2 = artist only, 3 = neither.

    The track matches by the cleaned substring OR by every meaningful word
    (so «№1. Mano» still matches «Mano»), the artist by substring or by at
    least half of its words («Bad Wolves» vs «Masked Wolf» shares nothing
    and must never match)."""
    t_l = str(title or "").lower()
    t_tokens = set(re.split(r"[^\w]+", t_l, flags=re.UNICODE))
    name_hit = bool(track_clean) and track_clean in t_l
    if not name_hit and track_tokens:
        name_hit = all(t in t_tokens for t in track_tokens)
    art_hit = False
    if artist_clean:
        art_hit = artist_clean in t_l
        if not art_hit and artist_tokens:
            found = sum(1 for t in artist_tokens if t in t_tokens)
            art_hit = found * 2 >= len(artist_tokens)
    if name_hit and art_hit:
        return 0
    if name_hit:
        return 1
    if art_hit:
        return 2
    return 3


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

    Wrong-artist gate: candidates whose title shares NOTHING with the track
    name or the artist (tier 3) are dropped whenever any related candidate
    exists; if the whole result list is unrelated, the track is marked
    no_match (ERR-6) instead of downloading a duration-similar video of a
    completely different song — unless fallback_to_closest is enabled.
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
    track_tokens = _word_tokens(track_l)
    artist_l = _clean(artist_name)
    artist_tokens = _word_tokens(artist_l)
    for r in candidates:
        r["_tier"] = _overlap_tier(r.get("title"), track_l, track_tokens,
                                   artist_l, artist_tokens)

    best_tier = min(r["_tier"] for r in candidates)
    if best_tier >= 3 and not fallback:
        # NOTHING in the results resembles the artist or the track: a
        # duration-similar video of a completely different song would win
        # here (the «Masked Wolf вместо Bad Wolves» case) — refuse instead.
        status.log.warning(
            "Матчер: ни один из %d результатов не содержит имени трека %r "
            "или исполнителя %r — случайное видео не качается (ERR-6)",
            len(candidates), track_name, artist_name)
        return [], "ERR-6"
    pool = [r for r in candidates if r["_tier"] < 3] \
        if best_tier < 3 else candidates
    dropped = len(candidates) - len(pool)
    if dropped:
        status.log.info(
            "Матчер: исключено %d кандидатов без имени трека и исполнителя "
            "в заголовке", dropped)

    have_dur = sp_sec > 0 and any((r.get("duration") or 0) > 0 for r in pool)
    if not have_dur:
        pool.sort(key=lambda r: (r["_penalty"], r["_tier"]))   # stable ties
        return pool, None

    def _diff(r):
        return abs((r.get("duration") or 0) - sp_sec)

    pool.sort(key=lambda r: (r["_penalty"], _diff(r), r["_tier"]))
    if _diff(pool[0]) <= tolerance_sec or fallback:
        return pool, None
    return [], "ERR-2"  # Duration mismatch


def find_best_match(results, spotify_duration_ms, track_name, artist_name,
                    blacklist, tolerance_sec, fallback, album_name=None):
    pool, err = rank_matches(results, spotify_duration_ms, track_name,
                             artist_name, blacklist, tolerance_sec, fallback,
                             album_name=album_name)
    return (pool[0] if pool else None), err

