"""How Khione picks songs for Lidarr YouTube Downloader. It imports this as khione_songs, from the
lines youtube-fixes.py adds.

On its own, the downloader knows an artist by one spelling, looks for every song on a compilation as
if it were by "Various Artists", and wants the song's whole title in the video's. So 今田勝 wasn't
Masaru Imada, and "青い影 = A Whiter Shade Of Pale" was never found under either name.

This asks MusicBrainz who each song is by and how else they're spelled, once an album. Then it looks
in YouTube Music's catalogue, where the record labels' own copies are, for that artist, title and
length. If the title isn't there, the album may be, in another language: スリル・イズ・ゴーン is
"Thrill Is Gone". It's the same album if its songs are about as long as ours, in the same order. Only a
song that isn't there either is searched for among everyone's videos. A fan's upload of it will do, if
its title names the song and the artist, in any language MusicBrainz or the catalogue has them in, and
it's as long.
"""
import logging
import re
import socket
import threading
import time
import unicodedata
from difflib import SequenceMatcher

logger = logging.getLogger(__name__)

SURE = 3            # seconds a catalogue song's length may be from MusicBrainz's, and still surely be the song
FAN = 5             # and how far off a fan's upload may be: they often have a little silence at the end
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
# Words in a video's title that say it's somebody playing along, a recording of a loudspeaker, or not the song at all.
PLAYED = re.compile(
    r"cover|てみた|てみました|歌い直し|歌う|歌枠|弾く|演奏|合奏|うたスキ|コピー|耳コピ|ドラム|空気録音|切り抜き|커버|"
    r"\b(?:tutorial|lesson|how to play|reaction|tabs?|drums?|guitar|bass|violin|ukulele|synthesia|midi|mmd|type beat|"
    r"mad|60(?:p|fps)|loop|\d+ hours?|teaser|trailer|preview|snippet|full album)\b")
# Words that change nothing.
SAME = re.compile(
    r"^(?:(?:\d{4} )?(?:digital(?:ly)? )?remaster(?:ed)?(?: \d{4})?(?: version)?|explicit|"
    r"(?:original|album|stereo|mono|lp|stereo lp|mono lp)(?: (?:mix|version|ver))?)$")
GUEST = re.compile(r"^(?:feat|ft|featuring)\b")
SOURCE = re.compile(r"^from\b")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
KATAKANA = re.compile(r"[\u30a1-\u30fa]")
BRACKETS = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]|【([^【】]*)】")
NUMBER = re.compile(r"\d+|\b[ivx]+\b")

_names = {}         # a plain name: every plain spelling of the same artist
_shown = {}         # and the same spellings as they're written
_translated = {}    # the last album's id: each recording's titles in other languages
_albums = {}        # the last album's id: the catalogue's songs for it, in the same order, or none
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


def _plain_name(name):
    """plain(), but without a "The", and an artist called just ・・・ is still someone."""
    name = re.sub(r"^the\s+", "", _clean(name).strip())
    return plain(name) or "".join(name.split())


def learn(names):
    known = {_plain_name(n) for n in names} - {""}
    with _lock:
        for name in known:
            _names[name] = _names.get(name, frozenset()) | known
            _shown[name] = _shown.get(name, frozenset()) | set(names)


def known_as(artist):
    """Every plain spelling of the artist, the given one included."""
    name = _plain_name(artist)
    return (_names.get(name, frozenset()) | {name}) - {""}


def is_artist(name, artist):
    """Whether a name is the artist's, alone or among others: 倖田來未&BoA is BoA too."""
    known = known_as(artist)
    return _plain_name(name) in known or any(_plain_name(n) in known for n in re.split(r"\s*[&,、/×]\s*", name or ""))


def own_channel(names, artist):
    """Whether one of the names a video gives for its channel is the artist's and nothing more.

    A fan's channel often has the artist's name in its own.
    """
    known = known_as(artist)
    for name in names:
        name = _plain_name(re.sub(r" - topic$|vevo$|\b(?:official|channel)\b|公式|オフィシャル|チャンネル", "", _clean(name).strip()))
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
        for wait in (60, 180, 0):   # it's often too busy for the app's own few tries, and without it 今田勝 isn't found
            answer = _musicbrainz_get(RELEASE + release["foreignReleaseId"],
                                      {"fmt": "json", "inc": "recordings+artist-credits+aliases"}, label="song artists")
            if answer is not None:
                break
            time.sleep(wait)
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

_ipv6 = (False, 0)  # whether it worked, and until when to believe that


def has_ipv6():
    """Whether YouTube can be reached over IPv6. Docker gives the container an address even where the home has none."""
    global _ipv6
    if time.monotonic() >= _ipv6[1]:
        try:
            where = socket.getaddrinfo("www.youtube.com", 443, socket.AF_INET6, socket.SOCK_STREAM)[0][4]
            socket.create_connection(where[:2], timeout=5).close()
            works = True
        except OSError:
            works = False
        _ipv6 = (works, time.monotonic() + 600)
    return _ipv6[0]


def _ask(what):
    """What the catalogue answers, or an empty list."""
    global _client
    from downloader import _ytmusicapi_client
    for _ in range(2):
        _client = _client or _ytmusicapi_client(via_vpn=True)
        if _client is None:
            return []
        try:
            return what(_client) or []
        except Exception as e:
            logger.info("   YouTube Music's catalogue couldn't be searched: %s", e)
            _client = None
    return []


def _search(query, kind="songs"):
    return _ask(lambda client: client.search(query, filter=kind, limit=20))


def _other_words(title):
    return set(OTHER.findall(_clean(title)))


def _as_long(track, song, most):
    """Whether they're about as long. MusicBrainz doesn't know how long every song is: then, by title."""
    if track.get("duration"):
        return abs(track["duration"] / 1000 - (song.get("duration_seconds") or 0)) <= most
    return compare(track.get("title") or "", song.get("title") or "") == "same"


def _same_album(ours, album_title, found):
    """Whether a catalogue album has the same songs in the same order. One of the two may have more at the end."""
    pairs = list(zip(ours, found.get("tracks") or []))
    if len(pairs) < 3 or _other_words(found.get("title")) != _other_words(album_title):
        return False
    if len(pairs) < 5:
        return len(pairs) == len(ours) and all(_as_long(t, f, SURE) for t, f in pairs)
    near, exact = (sum(_as_long(t, f, most) for t, f in pairs) / len(pairs) for most in (MAYBE, SURE))
    return (near >= 0.8 and exact >= 0.3) or (near == 1 and len(pairs) >= 6)


def _both_scripts(artist):
    """The artist's name, and if it isn't in Latin letters, the shortest one that is."""
    latin = min((n for n in _shown.get(_plain_name(artist), ()) if not CJK.search(n)), key=len, default="")
    return [artist, latin] if latin and CJK.search(artist) else [artist]


def _on_album(track, album, artists, seen):
    """This song's place on the album the catalogue has under another name, or None. seen: albums it may be."""
    ours = sorted(album.get("tracks") or [], key=lambda t: (t.get("mediumNumber") or 1, t.get("absoluteTrackNumber") or 0))
    title, key = album.get("title") or "", album.get("id")
    if not key or len(ours) < 3:
        return None
    if key not in _albums:
        _albums.clear()
        owner = (album.get("artist") or {}).get("artistName") or artists[0]
        names = _both_scripts(owner)
        # An album with a Japanese title here may only be there in English, so the artist's other albums too.
        alone = names[-1:] if CJK.search(title + owner) else []
        found_albums = [f for query in [f"{name} {title}" for name in names] + alone for f in _search(query, "albums")]
        for found in reversed(found_albums):
            if any(is_artist(a.get("name"), owner) for a in found.get("artists") or []) or compare(title, found.get("title") or ""):
                seen.insert(0, found.get("browseId"))
        _albums[key] = []
        for number in list(dict.fromkeys(filter(None, seen)))[:20]:
            found = _ask(lambda client: client.get_album(number)) or {}
            if _same_album(ours, title, found):
                _albums[key] = found["tracks"]
                break
    for mine, song in zip(ours, _albums[key]):
        if mine.get("foreignRecordingId") == track.get("foreignRecordingId"):
            # Without a video, it can't be played in this country.
            fits = song.get("videoId") and song.get("duration_seconds") and _as_long(track, song, MAYBE)
            fits = fits and _other_words(song.get("title")) == _other_words(track.get("title"))
            return song if fits else None
    return None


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


def _candidate(song, title, sure, same):
    by = " / ".join(a.get("name") or "" for a in song.get("artists") or [])
    logger.info("   YouTube Music's catalogue has '%s' by %s for '%s'%s", song["title"], by, title, "" if sure else ", maybe")
    return {"url": f"https://music.youtube.com/watch?v={song['videoId']}", "title": song["title"], "channel": by,
            "duration": int(song["duration_seconds"]), "score": 1.0, "source": "ytmusic", "matched_by": "catalogue",
            "from_official_album": sure, "by_artist": same}


def from_catalogue(track, album, artist, banned):
    """The downloader's candidates for this song from YouTube Music's catalogue.

    One that's surely the song, or up to three that its sound has to prove.
    """
    title, seconds = track.get("title") or "", (track.get("duration") or 0) / 1000
    others = [t.get("title") or "" for t in album.get("tracks") or []]
    owner = (album.get("artist") or {}).get("artistName") or ""
    # A guest's song may be listed under the album's artist. "Various Artists" are nobody.
    artists = [*(track.get("by") or [artist]), *([owner] if owner and owner != "Various Artists" else [])]
    if not title:
        return []
    queries = [f"{name} {title}" for name in _both_scripts(artists[0])] if seconds > 0 else []
    maybe, seen, answered = {}, [], seconds <= 0
    for query in queries:
        results = _search(query)
        answered = answered or bool(results)
        seen += [(s.get("album") or {}).get("id") for s in results if abs((s.get("duration_seconds") or 0) - seconds) <= SURE
                 and any(is_artist(a.get("name"), artist) for a in s.get("artists") or [] for artist in artists)]
        for same, sure, song in pick(results, artists, title, seconds, others):
            # A video is banned when its sound isn't on record as this song. Surely the song, that doesn't matter.
            if not sure and any(song["videoId"] in url for url in banned or ()):
                continue
            found = _candidate(song, title, sure, same)
            if sure:
                return [found]
            maybe.setdefault(song["videoId"], found)
    if answered and (song := _on_album(track, album, artists, seen)):
        return [_candidate(song, title, True, True)]
    return list(maybe.values())[:3]


# --- fans' uploads ---

def _names_artist(text, artist):
    text, bare = plain(text), "".join(_clean(text).split())
    return any(n in (text if plain(n) else bare) for n in known_as(artist) if len(n) >= (2 if CJK.search(n) else 3))


def _sounds(text):
    """The text's consonants, about as Japanese has them: ペインテッド・パラダイス and Painted Paradise are both pntdprds."""
    sounds = ""
    for c in unicodedata.normalize("NFC", _clean(text)):
        kana = unicodedata.name(c, "").rpartition("KATAKANA LETTER ")[2] if "ァ" <= c <= "ヺ" else c
        sounds += "" if kana.startswith("SMALL ") else kana.lower()
    sounds = re.sub(r"[^a-z]", "", sounds)
    for english, japanese in (("th", "s"), ("ch", "t"), ("sh", "s"), ("ph|wh|f", "h"), ("c(?=[eiy])", "s"), ("ck|[cq]", "k"),
                              ("x", "ks"), ("[jz]", "s"), ("v", "b"), ("r(?![aeiou])", ""), ("l", "r"), ("[aeiouwy]", "")):
        sounds = re.sub(english, japanese, sounds)
    return re.sub(r"(.)\1+", r"\1", sounds)


def _sounds_like(title, video_title):
    """Whether the video's title has this one as it sounds, where one of them is in katakana and the other isn't."""
    for part in re.split(r"\s[-–—|]\s|[/／|()（）\[\]【】「」『』●]", video_title):
        kana = [bool(KATAKANA.search(t)) for t in (title, part)]
        if kana[0] != kana[1] and not any(re.search(r"[\u3040-\u309f\u3400-\u9fff]", t) for t in (title, part)):
            a, b = _sounds(title), _sounds(part)
            if min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.85:
                return True
    return False


def fan_copy(video, titles, artists, seconds, album_title="", others=()):
    """Whether a video is the song itself, going by its title, its length and whose it says it is."""
    name = video.get("title") or ""
    if not seconds or abs((video.get("duration") or 0) - seconds) > FAN:
        return False
    # "Song (Artist)" is mostly how a cover names the original. With a year, it's an old record.
    whose = BRACKETS.sub(lambda m: m[0] if m[0][0] != "(" or re.search(r"\b(?:19|20)\d\d\b", m[0]) or not any(_names_artist(m[0], a) for a in artists)
                         else " ", name.replace("（", "(").replace("）", ")"))
    if not any(_names_artist(f"{whose} {video.get('channel') or ''}", a) for a in artists):
        return False
    if set(PLAYED.findall(_clean(name))) - set(PLAYED.findall(_clean(" ".join(titles)))):
        return False
    for title in titles:
        # A title without its "extended" will do here, as the length shows which one it is.
        if not in_title(title, name) and not (_other_words(title) == _other_words(name) and _sounds_like(title, name)):
            continue
        # "Breeze" is in "Ocean Breeze" too, and an album's title is in many a video of its other songs.
        rivals = [plain(o) for o in others if plain(o) and plain(o) not in map(plain, titles)]
        ours = plain(title)
        if not any(o in plain(name) and (ours in o or (ours == plain(album_title) and o not in ours)) for o in rivals):
            return True
    return False


def _translations(track, album):
    """The song's titles in other languages and alphabets, as MusicBrainz has them."""
    key = album.get("foreignAlbumId")
    if not key:
        return []
    if key not in _translated:
        _translated.clear()
        titles = _translated[key] = {}
        try:
            from metadata import _musicbrainz_get
            answer = _musicbrainz_get(RELEASE.rstrip("/"), {"release-group": key, "status": "pseudo-release", "inc": "recordings",
                                                            "fmt": "json", "limit": 25}, label="translated titles")
            for release in (answer.json() if answer is not None else {}).get("releases") or []:
                for medium in release.get("media") or []:
                    for t in medium.get("tracks") or []:
                        titles.setdefault((t.get("recording") or {}).get("id"), []).append(t.get("title") or "")
        except Exception as e:
            logger.info("   Couldn't ask MusicBrainz for translated titles: %s", e)
    return [t for t in _translated[key].get(track.get("foreignRecordingId"), []) if t]


def with_fans(found, track, album, artist, banned):
    """The downloader's candidates, the fans' copies among them marked, or some more of those if it has none."""
    title, seconds = track.get("title") or "", (track.get("duration") or 0) / 1000
    owner = (album.get("artist") or {}).get("artistName") or ""
    artists = [a for a in dict.fromkeys([*(track.get("by") or [artist]), owner]) if a and a != "Various Artists"]
    if not title or not seconds or not artists:
        return found
    ours = sorted(album.get("tracks") or [], key=lambda t: (t.get("mediumNumber") or 1, t.get("absoluteTrackNumber") or 0))
    others = [t.get("title") or "" for t in ours]
    # The catalogue may have the album in another language, even where the song can't be played.
    listed = [song.get("title") for mine, song in zip(ours, _albums.get(album.get("id")) or [])
              if mine.get("foreignRecordingId") == track.get("foreignRecordingId")]
    titles = list(dict.fromkeys(filter(None, [title, *listed])))

    def fits(video):
        return fan_copy(video, titles, artists, seconds, album.get("title") or "", others)
    fans, asked = [], set()
    for more in (lambda: [], lambda: _translations(track, album)):
        titles = list(dict.fromkeys([*titles, *more()]))
        for video in found:
            if fits(video):
                video.update(fan=True, score=1.0)
        if any(v.get("fan") for v in found):
            return found
        for query in [f"{name} {t}" for t in titles[:4] for name in _both_scripts(artists[0])]:
            if query in asked:
                continue
            asked.add(query)
            for song in _search(query, "videos"):
                by = " / ".join(a.get("name") or "" for a in song.get("artists") or [])
                video = {"url": f"https://www.youtube.com/watch?v={song.get('videoId')}", "title": song.get("title") or "",
                         "channel": by, "duration": int(song.get("duration_seconds") or 0), "score": 1.0, "fan": True}
                if (song.get("videoId") and fits(video) and video["url"] not in [f["url"] for f in fans]
                        and not any(song["videoId"] in url for url in banned or ())):
                    fans.append(video)
        if fans:
            fans.sort(key=lambda v: abs(v["duration"] - seconds))
            logger.info("   A fan's upload may be '%s': '%s'", title, fans[0]["title"])
            return [*fans[:3], *found]
    return found


def rather(candidate, kept):
    """Whether to keep this one, of those AcoustID doesn't know: the artist's own before a fan's."""
    if kept:
        return bool(candidate.get("by_artist")) and not kept.get("by_artist")
    return bool(candidate.get("by_artist") or candidate.get("fan"))
