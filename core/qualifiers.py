"""Performance-type qualifiers: concerts and vocal-stripped versions must
not sneak into the library — and versions must match THEMSELVES.

The matcher's stop-word list deliberately strips words like "live" from
titles while comparing — that made a "(Live)" recording score IDENTICALLY
to the studio track. Worse, an ACOUSTIC track (an acoustic album) would
either tie with the studio version or lose to it: the library contains both
performances, and «акустик — акустик, обычный — обычный» requires pairing
by qualifier, not just by name.

So this module classifies raw titles into families, independent of token
matching:

  * drop families (karaoke, минус, instrumental, no-vocal, backing track)
    — never offered for download;
  * soft families (live/концерт, acoustic/акустика, cover, sped up/slowed,
    remix, snippet) — a candidate is penalised for every family it has
    that the TRACK does not expect (expected = families found in the
    track's own name + its ALBUM name), and for every expected family it
    lacks. That makes «Привычка» from an «Акустика» album prefer the
    acoustic upload while a regular album track prefers the studio one.

Words that are part of the track's/artist's/album's own name are exempt —
the band «Live», an artist «Минус», a song «Живая» are names, not
qualifiers.
"""
import re

# Voice gone / singalong backing: never download.
_DROP = [
    r"karaoke", r"караоке",
    r"instrumental", r"инструментал\S*",
    r"минус(?:овк\w*|овки)?", r"минусовк\w*",
    r"no\s+vocals?", r"vocals?\s+removed", r"без\s+вокала",
    r"без\s+голоса", r"вырезан\S*\s+голос\S*",
    r"backing\s+track",
    # Spoken-word content masquerading as tracks: podcast episodes and
    # audiobook chapters matched by name (real downloads: «подкасты вместо
    # Altare и FFH»). «radio» deliberately absent — «radio edit» is a
    # legitimate official mix, not spoken word.
    r"podcasts?", r"подкаст\S*",
    r"audiobooks?", r"аудиокниг\w*",
    r"interviews?", r"интервью",
]

# Different performance of the song; family-tagged so versions can be
# matched to themselves (acoustic album -> acoustic uploads).
_SOFT_FAMILIES = [
    ("live", [r"live", r"вживую", r"концерт\S*", r"concert",
              r"soundcheck", r"rehearsal", r"репетиция\S*",
              r"премьера\s+песни"]),
    ("acoustic", [r"acoustic", r"акуст\S*", r"unplugged"]),
    ("cover", [r"cover", r"кавер\S*"]),
    ("speed", [r"sped\s*up", r"slowed(?:\s*\+\s*reverb)?", r"reverb",
               r"nightcore", r"daycore"]),
    ("remix", [r"remix", r"ремикс\S*"]),
    ("snippet", [r"snippet", r"отрывок"]),
]

_DROP_RE = [re.compile(r"\b" + p + r"\b", re.IGNORECASE) for p in _DROP]
_SOFT_RES = [(fam, [re.compile(r"\b" + p + r"\b", re.IGNORECASE)
                    for p in pats])
             for fam, pats in _SOFT_FAMILIES]


def _own_words(*texts):
    """Words that belong to the track/artist/album themselves (casefolded)."""
    words = set()
    for text in texts:
        for w in re.findall(r"[\wа-яё]+", str(text or "").lower(), re.UNICODE):
            if w:
                words.add(w)
    return words


def _family_hits(regexes, title, own):
    for rx in regexes:
        for m in rx.finditer(title or ""):
            token = re.sub(r"\s+", " ", m.group(0).lower())
            parts = token.split(" ")
            # A word is a qualifier only when it is NOT part of the track's/
            # artist's/album's own name ("Live" the band, «Минус» the song).
            if all(p not in own for p in parts):
                return token
    return None


def analyze(title, track_name=None, artist_name=None, album_name=None):
    """Raw-title qualifier analysis: ``{"drop": bool, "families": set}``.

    Only the track's and artist's own words are exempt from qualification;
    the ALBUM name deliberately is not — it is the marker of the expected
    version («Акустика» => acoustic), and a candidate quoting it must still
    be classified.
    """
    own = _own_words(track_name, artist_name)
    drop = _family_hits(_DROP_RE, title, own) is not None
    families = {fam for fam, regexes in _SOFT_RES
                if _family_hits(regexes, title, own)}
    return {"drop": drop, "families": families}


def expected_families(track_name=None, album_name=None, artist_name=None):
    """The performance families the TRACK itself is (its name + album)."""
    combined = " ".join(str(t) for t in (track_name, album_name) if t)
    if not combined.strip():
        return set()
    info = analyze(combined, track_name, artist_name)
    return info["families"]   # drop families are never "expected"


def classify(title, track_name=None, artist_name=None):
    """``"drop"`` | ``"penalty"`` | ``""`` for a raw video title (compat)."""
    info = analyze(title, track_name, artist_name)
    if info["drop"]:
        return "drop"
    if info["families"]:
        return "penalty"
    return ""


def penalty(candidate_families, expected):
    """How many ways the candidate's version differs from the expected one:
    families it has but the track does not, plus expected ones it lacks."""
    return len(candidate_families - expected) + len(expected - candidate_families)
