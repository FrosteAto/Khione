// What every page of the dashboard is built on: its life inside Home Assistant, the light and dark
// look, and the small helpers more than one page needs.
import { SHARED_TOKENS_CSS } from "./_tokens.js";

// ---- one page ----

// A page extends this with its own `static css` and `static html`, and
//   _start()           once, after its HTML is there
//   _renderLiveData()  after that, and every time anything in the house changes
// Everything it shows is in this._root, Home Assistant is this._hass.
export class KhionePanel extends HTMLElement {
  static observedAttributes = ["data-theme"];

  constructor() {
    super();
    this._root = this.attachShadow({ mode: "open" });
    this._rendered = false;
  }

  // Home Assistant takes a page off the screen when its tab has been hidden for a while, and later
  // puts the same one back.
  connectedCallback() {
    onScreen.add(this);
    followTheClock();
  }
  disconnectedCallback() {
    onScreen.delete(this);
  }

  // Home Assistant sets these from outside.
  set hass(hass) {
    this._hass = hass;
    this._render();
  }
  set narrow(narrow) {
    this._narrow = narrow;
    this._showMenuButton();
  }

  _render() {
    if (!this._hass) return;
    if (!this._rendered) {
      loadFonts();
      this._root.innerHTML =
        `<style>${SHARED_TOKENS_CSS}${this.constructor.css}</style>${this.constructor.html}`;
      this._addMenuButton();
      this._root.getElementById("theme-toggle").addEventListener("click", () => {
        this.setAttribute("data-theme", this.getAttribute("data-theme") === "dark" ? "light" : "dark");
      });
      this.attributeChangedCallback();
      this._start();
      this._rendered = true;
    }
    this._renderLiveData();
  }

  _start() {}
  _renderLiveData() {}

  // The button shows what it changes to.
  attributeChangedCallback() {
    const icon = this._root.getElementById("theme-toggle-icon");
    if (icon) icon.innerHTML = this._themeIcon(this.getAttribute("data-theme") === "dark");
  }
  _themeIcon(dark) {
    return dark ? '<use href="#i-sun"></use>' : '<use href="#i-moon"></use>';
  }

  // Home Assistant gives these pages no bar at the top. Without this button there's no way to the
  // menu on a phone.
  _addMenuButton() {
    const btn = document.createElement("button");
    btn.id = "khione-mobile-menu-btn";
    btn.type = "button";
    btn.setAttribute("aria-label", "Open menu");
    btn.textContent = "☰";
    btn.style.cssText =
      "display:none;position:fixed;top:12px;left:12px;z-index:1000;" +
      "width:40px;height:40px;border-radius:50%;border:none;" +
      "background:var(--card-bg);color:var(--ink);font-size:20px;" +
      "line-height:40px;padding:0;box-shadow:0 2px 6px rgba(0,0,0,.25);cursor:pointer;";
    btn.addEventListener("click", () => {
      this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
    });
    this._root.appendChild(btn);
    this._showMenuButton();
  }
  _showMenuButton() {
    const btn = this._root.getElementById("khione-mobile-menu-btn");
    if (btn) btn.style.display = this._narrow ? "block" : "none";
    this.toggleAttribute("data-narrow", !!this._narrow);
  }

  // Loads a script from outside. The browser refuses it if it isn't exactly the file it was when
  // the fingerprint was taken.
  _loadScript({ src, integrity }, then) {
    const script = document.createElement("script");
    Object.assign(script, { src, integrity, crossOrigin: "anonymous", onload: then });
    this._root.appendChild(script);
  }
}

// Fonts named inside a page's own shadow tree are never loaded, only those of the document around it.
function loadFonts() {
  if (document.head.querySelector("[data-khione-fonts]")) return;
  const sheet = document.createElement("link");
  sheet.rel = "stylesheet";
  sheet.href = "https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600;700&family=Satisfy&display=swap";
  sheet.setAttribute("data-khione-fonts", "");
  document.head.appendChild(sheet);
}

// Light from 6:00 to 17:00, dark otherwise. It's set again every minute, so the button on the page
// only changes it for a moment: a screen on the wall shouldn't stay the way somebody left it days ago.
const onScreen = new Set();

function followTheClock() {
  const hour = new Date().getHours();
  for (const panel of onScreen) panel.setAttribute("data-theme", hour >= 6 && hour < 17 ? "light" : "dark");
}

setInterval(followTheClock, 60000);

// ---- helpers ----

export function escapeHtml(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

// Links in the news come from other people: only ever link to web pages.
export function webLink(url) {
  return /^https?:\/\//i.test(url || "") ? url : "";
}

// An attribute of a sensor that may not be there yet.
export function attr(stateObj, name, fallback) {
  return stateObj?.attributes?.[name] ?? fallback;
}

// From the collectors, in seconds since 1970. Nothing means it never happened, which isn't the same
// as not knowing.
export function fmtAgo(epochSeconds) {
  if (epochSeconds == null) return null;
  const diffMin = Math.max(0, Math.round((Date.now() - epochSeconds * 1000) / 60000));
  if (diffMin < 1) return "just now";
  if (diffMin < 60) return diffMin + "m ago";
  const diffH = Math.round(diffMin / 60);
  if (diffH < 24) return diffH + "h ago";
  return Math.round(diffH / 24) + "d ago";
}

// From Home Assistant and the news, as a date in words.
export function timeAgo(dateStr) {
  const t = Date.parse(dateStr);
  return isNaN(t) ? "—" : fmtAgo(t / 1000);
}

export const CONDITION_LABEL = {
  "clear-night": "Clear",
  cloudy: "Cloudy",
  exceptional: "Exceptional",
  fog: "Fog",
  hail: "Hail",
  lightning: "Lightning",
  "lightning-rainy": "Lightning, rain",
  partlycloudy: "Partly cloudy",
  pouring: "Heavy rain",
  rainy: "Rain",
  snowy: "Snow",
  "snowy-rainy": "Sleet",
  sunny: "Sunny",
  windy: "Windy",
  "windy-variant": "Windy",
};

export function conditionLabel(condition) {
  if (!condition) return "—";
  return CONDITION_LABEL[condition] || condition.charAt(0).toUpperCase() + condition.slice(1);
}

// What needs a person to do something. Somebody being banned isn't: that's the defences at work.
export function computeCritical(secAttrs, sysAttrs, patAttrs, netAttrs) {
  const reasons = [];
  if (secAttrs.auditd_active === undefined) reasons.push("security data unavailable");
  // It's collected every 10 minutes. Once that stops, what it said last stays there.
  else if (!(secAttrs.checked_at > Date.now() / 1000 - 3600)) reasons.push("security data is more than an hour old");
  if (secAttrs.aide_status === "changes_detected") reasons.push("AIDE detected file changes");
  if (secAttrs.aide_status === "failed") reasons.push("AIDE couldn't check for file changes");
  if (secAttrs.auditd_active === false) reasons.push("auditd is down");
  if (secAttrs.fail2ban_active === false) reasons.push("fail2ban is down");
  if (secAttrs.crowdsec_active === false) reasons.push("CrowdSec is down");
  const unusualOutbound = Number(netAttrs.unusual_outbound) || 0;
  if (unusualOutbound > 0) reasons.push(unusualOutbound + " unusual outbound connection" + (unusualOutbound === 1 ? "" : "s"));
  const secUpdates = Number(sysAttrs.security_updates) || 0;
  if (secUpdates > 0) reasons.push(secUpdates + " known CVE" + (secUpdates === 1 ? "" : "s") + " on installed packages");
  const newsUnread = Number(patAttrs.news_unread) || 0;
  if (newsUnread > 0) reasons.push(newsUnread + " unread Arch News item" + (newsUnread === 1 ? "" : "s") + " blocking auto-updates");
  return { critical: reasons.length > 0, reason: reasons.join("; ") };
}
