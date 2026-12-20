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


_CHANNEL_SUFFIXES = {
    "vevo", "official", "topic", "music", "tv", "records", "band",
    "channel", "thevoice", "hd", "hq", "label", "fan", "fanclub",
}


def _channel_affinity(channel, artist_l, artist_tokens):
    """True when the video's CHANNEL matches/resembles the artist's name
    («Altare - Topic», «FFH Official», «Bad Wolves» on «BadWolvesVEVO»).

    Word-boundary rules (mirroring _overlap_tier's artist gate): the artist
    name must appear as a whole word inside the channel name, or every
    meaningful artist word must be present among the channel's tokens —
    so the artist «Mano» does NOT match a channel «Manos de Piedra».
    """
    ch_l = str(channel or "").lower()
    if not ch_l or not artist_l:
        return False
    if re.search(r"\b" + re.escape(artist_l) + r"\b", ch_l):
        return True
    ch_tokens = set(re.split(r"[^\w]+", ch_l, flags=re.UNICODE))
    art_tokens = set(artist_tokens or [])
    if art_tokens and art_tokens <= ch_tokens:
        return True
    # Glued official handles: «AltareVEVO», «BadWolvesVEVO» (glued two-word
    # name + suffix), «AltareFanClub»…
    glued = artist_l.replace(" ", "")
    for a in (art_tokens | {glued} if glued else art_tokens):
        if not a:
            continue
        for t in ch_tokens:
            if t.startswith(a) and t[len(a):] in _CHANNEL_SUFFIXES:
                return True
    return False


def _channel_similarity(channel, artist_l, artist_tokens):
    """GRADED channel-name similarity (0.5.74): 0 = official-like channel
    (full artist name / glued handle), 1 = partially similar («Falling
    Reverse», «Imagine Dragons Music», a glued-name prefix), 2 = unrelated.

    «если канал не задан приоритет будет отдаваться каналу с наиболее
    похожим названием»: without a pinned channel the candidate from the
    channel whose NAME most resembles the artist wins inside its penalty
    class — «zombified» by Falling In Reverse downloaded from a random
    channel's upload instead of the official one. Partial similarity is a
    soft tiebreaker only: it never excludes candidates and never beats a
    better penalty class (0.5.60 ordering unchanged).
    """
    ch_l = str(channel or "").lower()
    if not ch_l or not artist_l:
        return 2
    if _channel_affinity(ch_l, artist_l, artist_tokens):
        return 0
    ch_tokens = set(re.split(r"[^\w]+", ch_l, flags=re.UNICODE))
    art_tokens = [t for t in (artist_tokens or []) if t]
    found = sum(1 for t in art_tokens if t in ch_tokens)
    if found * 2 >= len(art_tokens) and found:
        # Most of the artist's words present («Falling Reverse» covers 2
        # of 3 words of «Falling In Reverse») — a likely fan/label channel,
        # still closer to the artist than a fully unrelated one.
        return 1
    glued = artist_l.replace(" ", "")
    if glued and any(t.startswith(glued) for t in ch_tokens):
        # A glued-name prefix with an unknown tail («FallingInReverseFan»,
        # «Manos» for «Mano») — not provably official, but clearly
        # artist-related. An exact glued token with a known suffix
        # («FallingInReverseVEVO») already returned 0 above.
        return 1
    return 2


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

    Artist-channel priority (0.5.60, graded in 0.5.74): inside the same
    penalty class a video whose CHANNEL matches or most resembles the
    artist's name ranks above any random reupload — duration and title
    tier decide only among equally-affine candidates. Results without a
    channel field behave as unrelated (order unchanged for zone searches
    that pass none).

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
        # Channel-name similarity (0.5.74), graded: 0 official-like channel,
        # 1 partially similar, 2 unrelated. Inside the same penalty class
        # the most artist-like channel floats above random reuploads, even
        # a duration-closer one — «первый попавшийся видос» больше не бьёт
        # оригинал с канала артиста (0.5.60), и частично похожий канал
        # бьёт посторонний (0.5.74).
        r["_ch"] = _channel_similarity(r.get("channel"), artist_l,
                                       artist_tokens)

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
        pool.sort(key=lambda r: (r["_penalty"], r["_ch"], r["_tier"]))
        return pool, None

    def _diff(r):
        return abs((r.get("duration") or 0) - sp_sec)

    pool.sort(key=lambda r: (r["_penalty"], r["_ch"], _diff(r), r["_tier"]))
    if _diff(pool[0]) <= tolerance_sec or fallback:
        return pool, None
    return [], "ERR-2"  # Duration mismatch


def find_best_match(results, spotify_duration_ms, track_name, artist_name,
                    blacklist, tolerance_sec, fallback, album_name=None):
    pool, err = rank_matches(results, spotify_duration_ms, track_name,
                             artist_name, blacklist, tolerance_sec, fallback,
                             album_name=album_name)
    return (pool[0] if pool else None), err

