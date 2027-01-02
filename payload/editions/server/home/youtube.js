// What khione-youtube-songs is fetching, has waiting, added and couldn't fetch.
"use strict";

const REFRESH_MS = 5 * 1000;
const STALE_S = 20 * 60;

const clock = (seconds) => new Date(seconds * 1000).toLocaleString("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit" });

const STATES = {
  fetching: () => "",
  waiting: () => "The next song starts within 6 minutes.",
  resting: (status) => `YouTube is refusing downloads for now. Next try: ${clock(status.rest_until)}.`,
  off: () => "The YouTube downloader isn't running. Set Up Downloads can switch it on.",
  done: (status) => (status.added.length || status.failed.length ? "Nothing left to fetch." : "No songs to fetch."),
};

const line = (song, note) => {
  const row = document.createElement("div");
  row.className = "song";
  for (const [name, text] of [["title", song.title], ["desc", `${song.artist} · ${song.album}`], ["port", note]]) {
    const part = document.createElement("span");
    part.className = name;
    part.textContent = text;
    row.append(part);
  }
  return row;
};

const fill = (id, songs, note) => {
  const section = document.getElementById(id);
  section.hidden = !songs.length;
  section.querySelector(".songs").replaceChildren(...songs.map((song) => line(song, note(song))));
  const count = section.querySelector(".count");
  if (count) count.textContent = songs.length;
};

let last = "";
const refresh = async () => {
  const say = (text) => {
    const state = document.getElementById("state");
    if (state.textContent !== text) state.textContent = text;
    state.hidden = !text;
  };
  try {
    const reply = await fetch("youtube/songs.json", { cache: "no-store" });
    if (!reply.ok) throw new Error(`HTTP ${reply.status}`);
    const text = await reply.text();
    const status = JSON.parse(text);
    const now = (Date.parse(reply.headers.get("Date")) || Date.now()) / 1000;
    const old = !(now - status.checked_at <= STALE_S);
    say(old ? `Out of date: last heard from ${clock(status.checked_at)}.` : STATES[status.state](status));
    if (text === last) return; // so a selection or scroll position survives
    fill("now", status.now ? [status.now] : [], (song) => `${song.percent}%`);
    document.querySelector("progress").value = status.now ? status.now.percent : 0;
    fill("failed", status.failed, (song) => song.why);
    fill("waiting", status.waiting, () => "");
    fill("added", status.added, (song) => clock(song.at));
    last = text;
  } catch {
    say("No word from the YouTube downloader yet. It starts a few minutes after the server does.");
  }
};
refresh();
setInterval(refresh, REFRESH_MS);
