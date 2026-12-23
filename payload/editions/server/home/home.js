// The Server's start page: links that work from wherever it was opened, and the status dots.
"use strict";

const REFRESH_MS = 60 * 1000;
const STALE_S = 180;

const written = document.body.dataset.host;
const here = location.hostname;

// The links are written with the Server's name, which only works at home. Opened by address,
// over the VPN say, point them at that address instead. Protocol and port stay as they are.
const rehost = (text) => text.replace(`//${written}`, `//${here}`);
if (here && here !== written) {
  for (const a of document.querySelectorAll("a[href]")) {
    const href = a.getAttribute("href");
    if (href.includes(`//${written}`)) a.setAttribute("href", rehost(href));
  }
  const share = document.getElementById("share");
  share.textContent = rehost(share.textContent);
}

const say = (text) => { document.getElementById("status").textContent = ` · ${text}`; };

const show = (services, downloads) => {
  for (const row of document.querySelectorAll(".row[data-id]")) {
    const state = services[row.dataset.id];
    const dot = row.querySelector(".dot");
    dot.classList.toggle("up", state === "up");
    dot.classList.toggle("down", state === "down");
    dot.title = state === "up" || state === "down" ? state : "";
  }
  for (const group of document.querySelectorAll('[data-group="downloads"]')) {
    for (const row of group.querySelectorAll(".row")) row.hidden = !downloads;
    group.querySelector(".unset").hidden = downloads;
  }
};

const refresh = async () => {
  try {
    const reply = await fetch("status/status.json", { cache: "no-store" });
    if (!reply.ok) throw new Error(`HTTP ${reply.status}`);
    const status = await reply.json();
    // The Server's own clock, so a phone with the wrong time doesn't call it out of date.
    const now = (Date.parse(reply.headers.get("Date")) || Date.now()) / 1000;
    if (!(now - status.checked_at <= STALE_S)) throw new Error("out of date");
    show(status.services, status.downloads !== false);
    const time = new Date(status.checked_at * 1000);
    say(`checked ${time.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`);
  } catch {
    show({}, true);
    say("status out of date");
  }
};
refresh();
setInterval(refresh, REFRESH_MS);

// navigator.clipboard needs https, so copy through a text box the old way.
for (const button of document.querySelectorAll(".copy")) {
  button.addEventListener("click", () => {
    const source = document.getElementById(button.dataset.copy);
    const box = document.createElement("textarea");
    box.value = source.textContent;
    box.className = "copybox";
    document.body.append(box);
    box.select();
    let copied = false;
    try { copied = document.execCommand("copy"); } catch { /* handled below */ }
    box.remove();
    if (copied) {
      button.textContent = "copied";
      setTimeout(() => { button.textContent = "copy"; }, 2000);
    } else {
      getSelection().selectAllChildren(source); // ready for Ctrl+C
    }
  });
}
