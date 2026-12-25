"""How Khione picks songs for Lidarr YouTube Downloader. It imports this as khione_songs, from the
lines youtube-fixes.py adds.

On its own, the downloader knows an artist by one spelling, looks for every song on a compilation as
if it were by "Various Artists", and wants the song's whole title in the video's. So 今田勝 wasn't
Masaru Imada, and "青い影 = A Whiter Shade Of Pale" was never found under either name.

This asks MusicBrainz who each song is by and how else they're spelled, once an album. Then it looks
in YouTube Music's catalogue, where the record labels' own copies are, for that artist, title and
length. Only a song that isn't there is searched for among everyone's videos.
"""
import logging
import re
import threading
import unicodedata
from difflib import SequenceMatcher

logger = logging.getLogger(__name__)

SURE = 3            # seconds a catalogue song's length may be from MusicBrainz's, and still surely be the song
MAYBE = 10          # and to be worth a listen: lengths taken from an old record are often a few seconds out
NOBODY = "89ad4ac3-39f7-470e-963a-56509c546377"    # MusicBrainz's "Various Artists"
RELEASE = "https://musicbrainz.org/ws/2/release/"

# Words that make it another recording: they have to be in both titles or in neither.
OTHER = re.compile(
    r"\b(?:live|remix(?:ed)?|cover(?:ed)?|karaoke|instrumental|inst|acapella|a cappella|off vocal|vocal|demo|acoustic|piano|"
    r"orchestral|orchestra|reprise|dub|nightcore|slowed|sped|reverb|rehearsal|medley|tribute|8d|bootleg|mashup|unplugged|"
    r"(?:international|japanese|english|korean|chinese|mandarin|french|german|spanish|italian|portuguese) ver(?:s|sion)?)\b"
    r"|ライブ|ライヴ|リミックス|カラオケ|カバー|インスト|オフボーカル|ピアノ|弾き語り")
# Words that make it another version, or a part.
VERSION = re.compile(
    r"\b(?:mix|version|vers?|edit|extended|radio|single|take|sessions?|tv|rough|alt|alternate|amended|lyrics|part|pt|"
    r"beginning|conclusion|complete|uncut)\b|バージョン|ヴァージョン|ミックス")
# And of those, the ones a video's title often leaves out. Its length still shows which it is.
LENGTH = re.compile(r"\b(?:extended|single|radio|full|long|short)\b|^(?:7|12)\W")
# Words that change nothing.
SAME = re.compile(
    r"^(?:(?:\d{4} )?(?:digital(?:ly)? )?remaster(?:ed)?(?: \d{4})?(?: version)?|explicit|"
    r"(?:original|album|stereo|mono|lp|stereo lp|mono lp)(?: (?:mix|version|ver))?)$")
GUEST = re.compile(r"^(?:feat|ft|featuring)\b")
SOURCE = re.compile(r"^from\b")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
BRACKETS = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]|【([^【】]*)】")
NUMBER = re.compile(r"\d+|\b[ivx]+\b")

_names = {}         # a plain name: every plain spelling of the same artist
_shown = {}         # and the same spellings as they're written
_client = None
_lock = threading.Lock()


def _clean(text):
    """Lower case, full-width letters made ordinary, and accents gone, but not が's and ぱ's marks."""
    text = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text or "").casefold())
    text = "".join(c for c in text if not unicodedata.combining(c) or c in "\u3099\u309a")
    return re.sub(r"[‐‑‒–—―]", "-", unicodedata.normalize("NFC", text)).replace("’", "'")


def plain(text):
    return re.sub(r"[\W_]+", "", _clean(text).replace("&", " and "))


# --- artists ---

def spellings(credit):
    """Every name a MusicBrainz artist credit gives: as printed, the artist's own, sorted and others."""
    artist = credit.get("artist") or {}
    names = [credit.get("name"), artist.get("name"), *(a.get("name") for a in artist.get("aliases") or [])]
    last, comma, first = (artist.get("sort-name") or "").partition(", ")
    names.append(f"{first} {last}" if comma else last)
    return [n for n in dict.fromkeys(names) if n]


def learn(names):
    known = {plain(n) for n in names} - {""}
    with _lock:
        for name in known:
            _names[name] = _names.get(name, frozenset()) | known
            _shown[name] = _shown.get(name, frozenset()) | set(names)


def known_as(artist):
    """Every plain spelling of the artist, the given one included."""
    name = plain(artist)
    return (_names.get(name, frozenset()) | {name}) - {""}


def is_artist(name, artist):
    """Whether a name is the artist's, alone or among others: 倖田來未&BoA is BoA too."""
    known = known_as(artist)
    return plain(name) in known or any(plain(n) in known for n in re.split(r"\s*[&,、/×]\s*", name or ""))


def own_channel(names, artist):
    """Whether one of the names a video gives for its channel is the artist's and nothing more.

    A fan's channel often has the artist's name in its own.
    """
    known = known_as(artist)
    for name in names:
        name = plain(re.sub(r" - topic$|vevo$|\b(?:official|channel)\b|公式|オフィシャル|チャンネル", "", _clean(name).strip()))
        if name in known or any(name == a + b for a in known for b in known if a != b):
            return True
    return False


def credit_songs(tracks, album):
    """Notes on each song who it's by, as MusicBrainz has it. Without an answer they stay as they are."""
    release = next((r for r in album.get("releases") or [] if r.get("monitored")), None) or {}
    if not tracks or not release.get("foreignReleaseId"):
        return
    try:
        from metadata import _musicbrainz_get
        answer = _musicbrainz_get(RELEASE + release["foreignReleaseId"], {"fmt": "json", "inc": "recordings+artist-credits+aliases"},
                                  label="song artists")
        found = answer.json() if answer is not None else {}
    except Exception as e:
        logger.info("   Couldn't ask MusicBrainz who the songs are by: %s", e)
        return
    credits = {t["recording"]["id"]: t["recording"].get("artist-credit") or []
               for medium in found.get("media") or [] for t in medium.get("tracks") or [] if t.get("recording")}
    for credit in [*(found.get("artist-credit") or []), *(c for by in credits.values() for c in by)]:
        if (credit.get("artist") or {}).get("id") != NOBODY:
            learn(spellings(credit))
    owner = (album.get("artist") or {}).get("artistName") or ""
    for track in tracks:
        by = credits.get(track.get("foreignRecordingId"))
        if not by:
            continue
        track["by"] = [c["name"] for c in by if c.get("name")]
        # The album's own artist stays as Lidarr writes it.
        if track["by"] and not any(is_artist(name, owner) for name in track["by"]):
            track["artist"] = "".join(c.get("name", "") + c.get("joinphrase", "") for c in by).strip()


# --- titles ---

def _taken_apart(title):
    """The title's names, the notes after them like (extended mix) or - Live 1984, and its OTHER words.

    A title given in two alphabets, like "青い影 = A Whiter Shade Of Pale", has both as its names.
    """
    text = _clean(title)
    notes = [next(n for n in m if n).strip() for m in BRACKETS.findall(text) if any(m)]
    text = " ".join(BRACKETS.sub(" ", text).split())
    parts = [p.strip(" -") for p in re.split(r"\s[-=|]\s|\s?/\s", text) if plain(p)]
    notes += [p for p in parts[1:] if VERSION.search(p) or OTHER.search(p)]
    parts = [p for p in parts if p not in notes]
    if len({bool(CJK.search(p)) for p in parts}) == 2:
        names = [" ".join(parts), *parts]
    else:
        names, notes = parts[:1], notes + parts[1:]
    notes = [n for n in notes if not GUEST.match(n) and not SAME.match(n) and not (SOURCE.match(n) and not OTHER.search(n))]
    other = set(OTHER.findall(" ".join([text, *notes])))
    names = [plain(n) for n in names if plain(n)]
    if not names:       # it's all in brackets
        return [plain(title)], [], other
    return names, [n for n in notes if plain(n) and plain(n) not in names], other


def compare(wanted, found):
    """"same" if the titles name the same recording, "maybe" if its sound has to prove it, or None."""
    if plain(wanted) and plain(wanted) == plain(found):
        return "same"
    (names, notes, other), (found_names, found_notes, found_other) = _taken_apart(wanted), _taken_apart(found)
    if other != found_other:
        return None
    missing = [n for n in notes if plain(n) not in [plain(f) for f in found_notes] + found_names]
    extra = [n for n in found_notes if plain(n) not in [plain(w) for w in notes] + names]
    if (missing and extra) or any(VERSION.search(n) for n in extra):
        return None
    if set(names) & set(found_names):
        return "maybe" if any(VERSION.search(n) for n in missing) else "same"
    if missing or extra:
        return None
    alike = max((SequenceMatcher(None, a, b).ratio() for a in names for b in found_names), default=0)
    numbers = [NUMBER.findall(_clean(t)) for t in (wanted, found)]
    return "maybe" if alike >= 0.85 and numbers[0] == numbers[1] else None


def in_title(wanted, video_title):
    """Whether a video's title has one of the song's names: "same", or "maybe" if it lacks the version."""
    names, notes, other = _taken_apart(wanted)
    video = plain(video_title)
    if other != set(OTHER.findall(_clean(video_title))):
        return None
    if not any(n in video for n in names if n == plain(wanted) or len(n) >= (2 if CJK.search(n) else 4)):
        return None
    missing = [n for n in notes if plain(n) not in video]
    if any(VERSION.search(n) and not LENGTH.search(n) for n in missing):
        return None
    return "maybe" if missing else "same"


def _fit(wanted, found):
    return 0 if plain(wanted) == plain(found) else {"same": 1, "maybe": 2, None: 3}[compare(wanted, found)]


def best_fit(title, found, others):
    """compare(), but None too for a title that fits another song of the album better."""
    ours = _fit(title, found)
    return None if any(_fit(o, found) < ours for o in others if plain(o) != plain(title)) else compare(title, found)


# --- the catalogue ---

def _search(query):
    global _client
    from downloader import _ytmusicapi_client
    for _ in range(2):
        _client = _client or _ytmusicapi_client(via_vpn=True)
        if _client is None:
            return []
        try:
            return _client.search(query, filter="songs", limit=20) or []
        except Exception as e:
            logger.info("   YouTube Music's catalogue couldn't be searched: %s", e)
            _client = None
    return []


def pick(results, artists, title, seconds, others=()):
    """The catalogue's songs that can be this one, best first, as (title's the same, surely the song, song)."""
    fits = []
    for song in results:
        names = [a.get("name") or "" for a in song.get("artists") or []]
        apart = abs((song.get("duration_seconds") or 0) - seconds)
        if not song.get("videoId") or apart > MAYBE or not any(is_artist(n, a) for n in names for a in artists):
            continue
        how = best_fit(title, song.get("title") or "", others)
        if how:
            sure = how == "same" and apart <= SURE
            fits.append(((not sure, how != "same", plain(title) != plain(song["title"]), apart), how == "same", sure, song))
    return [fit[1:] for fit in sorted(fits, key=lambda f: f[0])]


def from_catalogue(track, album, artist, banned):
    """The downloader's candidates for this song from YouTube Music's catalogue.

    One that's surely the song, or up to three that its sound has to prove.
    """
    title, seconds = track.get("title") or "", (track.get("duration") or 0) / 1000
    others = [t.get("title") or "" for t in album.get("tracks") or []]
    artists = track.get("by") or [artist]
    if not title or seconds <= 0:
        return []
    latin = min((n for n in _shown.get(plain(artists[0]), ()) if not CJK.search(n)), key=len, default="")
    queries = [f"{artists[0]} {title}"] + ([f"{latin} {title}"] if latin and CJK.search(artists[0]) else [])
    maybe = {}
    for query in queries:
        for same, sure, song in pick(_search(query), artists, title, seconds, others):
            # A video is banned when its sound isn't on record as this song. Surely the song, that doesn't matter.
            if not sure and any(song["videoId"] in url for url in banned or ()):
                continue
            by = " / ".join(a.get("name") or "" for a in song["artists"])
            logger.info("   YouTube Music's catalogue has '%s' by %s for '%s'%s", song["title"], by, title, "" if sure else ", maybe")
            found = {"url": f"https://music.youtube.com/watch?v={song['videoId']}", "title": song["title"], "channel": by,
                     "duration": int(song["duration_seconds"]), "score": 1.0, "source": "ytmusic", "matched_by": "catalogue",
                     "from_official_album": sure, "by_artist": same}
            if sure:
                return [found]
            maybe.setdefault(song["videoId"], found)
    return list(maybe.values())[:3]
