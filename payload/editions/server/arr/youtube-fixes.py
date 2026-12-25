"""Khione's fixes to Lidarr YouTube Downloader 2.0.2, applied each time its container starts.

    youtube-fixes.py COMMAND [ARGUMENT...]

The compose file runs this inside the youtube container, where it changes the files in /app and
then becomes COMMAND, the image's own start script. If the code isn't what it expects, it
changes nothing and stops, because without these the wrong songs get in:

1. Titles in Japanese, Greek, Cyrillic and so on were reduced to nothing, so one such album was
   taken for another.
2. yt-dlp's own choice of YouTube player is tried first. The fixed list began with ones YouTube
   refuses.
3. A high AcoustID score only means the sound is some known recording: a remake or a cover scores
   1.0 too. So the title has to match as well.
4. A song AcoustID doesn't know is kept only from the artist's own channel or album. It used to be
   kept whoever uploaded it, karaoke versions included. A channel that only has the artist's name
   in its own, as a fan's often does, isn't the artist's.
5. The same goes for every song while AcoustID can't be reached.
6. It kept 200 albums at most, waiting ones included. With more than that in its queue it dropped
   each finished one before Lidarr had imported it. Lidarr clears them itself once it's done.
"""
import os
import sys

APP = "/app"
FIXES = {
    "download_client.py": [(
        '_HISTORY_LIMIT = 200\n', '_HISTORY_LIMIT = 1_000_000\n'), (
        '    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()\n',
        '    import unicodedata\n'
        '    text = unicodedata.normalize("NFKC", text or "").casefold()\n'
        '    return re.sub(r"[\\W_]+", " ", text).strip() or text.strip()\n')],
    "downloader.py": [(
        '    clients_to_try = _client_fallback_chain(config, is_music) + [None]\n',
        '    clients_to_try = [None] + _client_fallback_chain(config, is_music)\n'), (
        'def _is_topic_channel(channel_name, artist_name):\n',
        'def _own_channel(names, artist):\n'
        '    def bare(name):\n'
        '        name = re.sub(r" - topic$|vevo$|\\b(?:official|channel)\\b|公式|オフィシャル|チャンネル", "", _fold(name).strip())\n'
        '        return re.sub(r"[\\W_]+", "", name)\n'
        '    return bool(bare(artist or "")) and bare(artist) in [bare(n) for n in names if n]\n\n\n'
        'def _is_topic_channel(channel_name, artist_name):\n'), (
        '            "provisional": provisional,\n        }\n',
        '            "provisional": provisional,\n'
        '            "by_artist": _own_channel(\n'
        '                [*channel.split(" / "), uploader_field]\n'
        '                + [a.get("name") if isinstance(a, dict) else str(a) for a in entry_artists], base_artist,\n'
        '            ),\n        }\n')],
    "fingerprint.py": [(
        'def verify_fingerprint(\n',
        'def _same_title(a, b):\n'
        '    import re\n'
        '    import unicodedata\n'
        '    a, b = (re.sub(r"[\\W_]+", "", unicodedata.normalize("NFKC", t or "").casefold()) for t in (a, b))\n'
        '    return bool(a) and a == b\n\n\n'
        'def verify_fingerprint(\n'), (
        '    expected_release_group_id=None, accept_score_threshold=0.98,\n):\n',
        '    expected_release_group_id=None, accept_score_threshold=0.98,\n    expected_title="",\n):\n'), (
        '    if best.get("acoustid_score", 0.0) >= accept_score_threshold:\n',
        '    if best.get("acoustid_score", 0.0) >= accept_score_threshold and _same_title(\n'
        '        best.get("acoustid_recording_title"), expected_title,\n    ):\n')],
    "processing.py": [(
        '                    expected_release_group_id=album_ctx.get("album_mbid"),\n',
        '                    expected_release_group_id=album_ctx.get("album_mbid"),\n'
        '                    expected_title=track_title,\n'), (
        '                if vresult is None:\n                    pass\n                elif vresult["status"] == "verified":\n',
        '                if vresult is None:\n'
        '                    vresult = {"status": "unverified", "fp_data": {}, "matched_id": None}\n'
        '                if vresult["status"] == "verified":\n'), (
        '                    if best_unverified_candidate is None:\n',
        '                    if best_unverified_candidate is None and candidate.get("by_artist"):\n')],
}


def fixed(name, text):
    """The file's text with its fixes, whether or not they were there already."""
    for old, new in FIXES[name]:
        if new in text:
            continue
        if text.count(old) != 1:
            sys.exit(f"youtube-fixes: {name} isn't the version these fixes are for. It should have this once, "
                     f"and has it {text.count(old)} times: {old.strip()}")
        text = text.replace(old, new)
    compile(text, name, "exec")
    return text


def main():
    texts = {}
    for name in FIXES:
        with open(os.path.join(APP, name), encoding="utf-8") as f:
            texts[name] = fixed(name, f.read())
    for name, text in texts.items():
        with open(os.path.join(APP, name), "w", encoding="utf-8") as f:
            f.write(text)
    print("youtube-fixes: applied", flush=True)
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
