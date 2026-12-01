"""Performance-type qualifiers: concerts and vocal-stripped versions must
not sneak into the library.

The matcher's stop-word list deliberately strips words like "live" from
titles while comparing — that made a "(Live)" recording score IDENTICALLY
to the studio track (tie broken by upload order), and vocal-stripped uploads
were only rejected when the user happened to blacklist the exact word. This
module classifies raw titles independently of token matching:

  * ``drop``     — vocal-removed class (karaoke, минус, instrumental, …):
                   never offered for download;
  * ``penalty``  — performance class (live/концерт, cover, sped up, …):
                   always ranks below a clean candidate, but stays in the
                   pool as a last resort.

Words that are part of the track's or artist's OWN name are exempt — the
band «Live», a song «Живая», «Минус» are real names, not qualifiers.
"""
import re

# Strong class: the voice is gone / it is a singalong backing.
_DROP = [
    r"karaoke", r"караоке",
    r"instrumental", r"инструментал\S*",
    r"минус(?:овк\w*|овки)?", r"минусовк\w*",
    r"no\s+vocals?", r"vocals?\s+removed", r"без\s+вокала",
    r"без\s+голоса", r"вырезан\S*\s+голос\S*",
    r"backing\s+track",
]

# Soft class: a different performance of the song, not the studio record.
_SOFT = [
    r"live", r"вживую", r"концерт\S*", r"concert",
    r"acoustic", r"акусти\S*", r"unplugged",
    r"cover", r"кавер\S*",
    r"sped\s*up", r"slowed(?:\s*\+\s*reverb)?", r"reverb",
    r"nightcore", r"daycore",
    r"rehearsal", r"репетиция\S*",
    r"soundcheck", r"премьера\s+песни",
    r"remix", r"ремикс\S*",
    r"snippet", r"отрывок",
]

_DROP_RE = [re.compile(r"\b" + p + r"\b", re.IGNORECASE) for p in _DROP]
_SOFT_RE = [re.compile(r"\b" + p + r"\b", re.IGNORECASE) for p in _SOFT]


def _own_words(track_name, artist_name):
    """Words that belong to the track/artist themselves (casefolded set)."""
    words = set()
    for text in (track_name or "", artist_name or ""):
        for w in re.findall(r"[\wа-яё]+", str(text).lower(), re.UNICODE):
            if w:
                words.add(w)
    return words


def _hits(regexes, title, own):
    for rx in regexes:
        for m in rx.finditer(title or ""):
            # A word is a qualifier only when it is NOT part of the
            # track's/artist's own name ("Live" the band, «Минус» the song).
            token = re.sub(r"\s+", " ", m.group(0).lower())
            parts = token.split(" ")
            if all(p not in own for p in parts):
                return token
    return None


def classify(title, track_name=None, artist_name=None):
    """``"drop"`` | ``"penalty"`` | ``""`` for a raw video title."""
    own = _own_words(track_name, artist_name)
    if _hits(_DROP_RE, title, own):
        return "drop"
    if _hits(_SOFT_RE, title, own):
        return "penalty"
    return ""
