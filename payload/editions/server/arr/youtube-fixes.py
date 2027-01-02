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
   1.0 too, and so does another artist's song of the same name. So the title and the artist have to
   match as well. From the artist's own channel, the title will do: AcoustID has songs under the
   wrong artist too.
   It also took any song of the album for the right one: now a numbered piece needs its own number.
4. A song AcoustID doesn't recognise used to be kept whatever it was, karaoke versions included. Now
   the artist's own upload comes first, then another uploader's that names the artist. See
   youtube_songs.py. One that AcoustID knows as something else is never kept.
5. The same goes for every song while AcoustID can't be reached.
6. It kept 200 albums at most, waiting ones included. With more than that in its queue it dropped
   each finished one before Lidarr had imported it. Lidarr clears them itself once it's done.
7. It missed songs that are there: every song on a compilation was looked for as "Various Artists",
   and an artist or a title written in another alphabet wasn't recognised. youtube_songs.py finds
   out who each song is by and looks in YouTube Music's own catalogue first.
8. Lidarr takes accents off what it searches for unless a site asks it not to, and to it ド is an
   accented ト. So albums by Bassekou Kouyaté, say, were never recognised as the ones it wanted.
9. When YouTube refuses this connection, it only stopped asking if it could change to another VPN
   address. Otherwise it went on day and night, and told Lidarr that each album it got to had failed,
   so Lidarr never picked those again. Now it rests for 6 hours and then starts that album anew.
10. While Lidarr restarts, as it does for its nightly update, every album it got to failed too. Now it
   waits a minute and tries that album again.
11. It only ever used IPv4, and YouTube can refuse a home's IPv4 address for days while its IPv6 one
   works. Now it uses IPv6 where there is any.
"""
import os
import sys

APP = "/app"
FIXES = {
    "download_client.py": [(
        '_HISTORY_LIMIT = 200\n', '_HISTORY_LIMIT = 1_000_000\n'), (
        '<search available="yes" ', '<search available="yes" searchEngine="raw" '), (
        '<audio-search available="yes"\'\n', '<audio-search available="yes" searchEngine="raw"\'\n'), (
        '    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()\n',
        '    import unicodedata\n'
        '    text = unicodedata.normalize("NFKC", text or "").casefold()\n'
        '    return re.sub(r"[\\W_]+", " ", text).strip() or text.strip()\n'), (
        '    elif result.get("error") == "Busy":\n',
        '    elif result.get("error") == "Busy" or result.get("retryable"):\n'
        '        if result.get("retryable"):\n            time.sleep(60)\n')],
    "downloader.py": [(
        'import yt_dlp\n', 'import khione_songs\nimport yt_dlp\n'), (
        '        if artist_lower not in r_artist_blob:\n',
        '        if artist_lower not in r_artist_blob and not any(\n'
        '            khione_songs.is_artist(a.get("name") if isinstance(a, dict) else str(a), artist)\n'
        '            for a in [r_artist_field, *r_artists_list]\n        ):\n'), (
        '    if ar and ar in ch:\n        return True\n',
        '    if (ar and ar in ch) or khione_songs.own_channel([channel_name], artist_name):\n        return True\n'), (
        '    return ch.endswith("- topic") and ar in ch\n',
        '    return ch.endswith("- topic") and (ar in ch or khione_songs.own_channel([channel_name], artist_name))\n'), (
        '        if track_norm and track_norm not in yt_norm:\n',
        '        if track_norm and track_norm not in yt_norm and not khione_songs.in_title(track_title_original, yt_title_raw):\n'), (
        '    clients_to_try = _client_fallback_chain(config, is_music) + [None]\n',
        '    clients_to_try = [None] + _client_fallback_chain(config, is_music)\n'), (
        '            "provisional": provisional,\n        }\n',
        '            "provisional": provisional,\n'
        '            "by_artist": khione_songs.own_channel(\n'
        '                [*channel.split(" / "), uploader_field]\n'
        '                + [a.get("name") if isinstance(a, dict) else str(a) for a in entry_artists], base_artist,\n'
        '            ) and khione_songs.in_title(track_title_original, yt_title_raw) == "same",\n        }\n'), (
        '    if abort_blocked:\n', '    if abort_blocked:\n        vpn.rest()\n'), (
        '        opts["source_address"] = "0.0.0.0"\n',
        '        opts["source_address"] = "::" if khione_songs.has_ipv6() else "0.0.0.0"\n')],
    "fingerprint.py": [(
        'import requests\n', 'import khione_songs\nimport requests\n'), (
        '    expected_release_group_id=None, accept_score_threshold=0.98,\n):\n',
        '    expected_release_group_id=None, accept_score_threshold=0.98,\n    expected_title="", expected_artists=(),\n):\n'), (
        '                if any(\n                    rg.get("id") == expected_release_group_id for rg in rgs\n',
        '                if khione_songs.same_number(recording.get("title"), expected_title) and any(\n'
        '                    rg.get("id") == expected_release_group_id for rg in rgs\n'), (
        '    if best.get("acoustid_score", 0.0) >= accept_score_threshold:\n',
        '    same = _extract_best_match(khione_songs.only_song(results, expected_title, expected_artists))\n'
        '    if same and same["acoustid_score"] >= accept_score_threshold:\n'
        '        best = same\n')],
    "processing.py": [(
        'import models\n', 'import khione_songs\nimport models\n'), (
        '            dedupe_plan.download, artist_name, album_title,\n            search_artist_source,\n        )\n',
        '            dedupe_plan.download, artist_name, album_title,\n            search_artist_source,\n        )\n'
        '        khione_songs.credit_songs(dedupe_plan.download, album)\n'), (
        '        base_query = f"{track_artist} {track_title} official audio"\n',
        '        main_artist = (track.get("by") or [track_artist])[0]\n'
        '        base_query = f"{main_artist} {track_title} official audio"\n'), (
        '                    " falling back to per-track search", track_title,\n                )\n            candidates = _search_candidates()\n',
        '                    " falling back to per-track search", track_title,\n                )\n'
        '            candidates = khione_songs.from_catalogue(\n'
        '                track, album, main_artist, banned_url_set,\n'
        '            ) or _search_candidates()\n'), (
        '                    expected_release_group_id=album_ctx.get("album_mbid"),\n',
        '                    expected_release_group_id=album_ctx.get("album_mbid"),\n'
        '                    expected_title=track_title,\n'
        '                    expected_artists=() if candidate.get("by_artist") else track.get("by") or [track_artist],\n'), (
        '                if vresult is None:\n                    pass\n                elif vresult["status"] == "verified":\n',
        '                if vresult is None:\n'
        '                    vresult = {"status": "unverified", "fp_data": {}, "matched_id": None}\n'
        '                if vresult["status"] == "verified":\n'), (
        '                    if best_unverified_candidate is None:\n',
        '                    if khione_songs.rather(candidate, best_unverified_candidate):\n'
        '                        _drop_held_unverified()\n'), (
        '            return search_youtube_candidates(\n                base_query,\n'
        '                track_title, track_duration_ms,\n'
        '                skip_check=_skip_check, banned_urls=banned_url_set,\n            )\n',
        '            return khione_songs.with_fans(search_youtube_candidates(\n                base_query,\n'
        '                track_title, track_duration_ms,\n'
        '                skip_check=_skip_check, banned_urls=banned_url_set,\n'
        '            ), track, album, main_artist, banned_url_set)\n'), (
        '        vpn.note_album_finished()',
        '        if client_grab and vpn.block_pending():\n'
        '            shutil.rmtree(album_path, ignore_errors=True)\n'
        '            return {"error": "Busy"}\n\n'
        '        vpn.note_album_finished()')],
    "vpn.py": [(
        '            return False  # nothing to rotate with: do not keep a stale flag\n',
        '            return True  # rest() comes once every way to ask was refused\n'), (
        'def blocks_seen():\n',
        'def rest():\n'
        '    if not control_url():\n'
        '        with _state_lock:\n'
        '            _state["blocks"] += 1\n'
        '            _state["rest_until"] = time.time() + 6 * 3600\n'
        '        logger.warning("YouTube refuses this connection: resting for 6 hours")\n\n\n'
        'def blocks_seen():\n'), (
        '    return bool(control_url(cfg)) and bool(cfg.get("vpn_rotate_on_block", True))\n',
        '    return not control_url(cfg) or bool(cfg.get("vpn_rotate_on_block", True))\n'), (
        '    if not rotates_on_block(cfg):\n        return False\n    with _state_lock:\n',
        '    if not rotates_on_block(cfg):\n        return False\n    with _state_lock:\n'
        '        if not control_url(cfg):\n'
        '            return time.time() < _state.get("rest_until", 0)\n')],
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
