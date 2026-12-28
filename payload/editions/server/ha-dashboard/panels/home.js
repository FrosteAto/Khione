// The Home page: the weather with what to wear, the news, and how the server is doing.
import { KhionePanel, escapeHtml, webLink, fmtAgo, timeAgo, conditionLabel, computeCritical } from "./_panel.js";

const PAGE_CSS = `
:host{
  /* One screen: main takes what height there is. */
  display:flex;
  flex-direction:column;
  --khione-deep:var(--green-ink);
  --khione-red:#c4553b;
  --shadow-c:112,77,44;
  --ink-rgb:40,54,24;
  --font-display:"Helvetica Neue", Helvetica, Arial, sans-serif;
  --font-body:'IBM Plex Mono', 'Courier New', monospace;
  --font-script:'Satisfy', cursive;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font-body);
  font-size: 15px;
  line-height: 1.55;
  position: relative;
  isolation: isolate;
}
:host([data-theme="dark"]){
  --khione-deep:var(--green-ink);
  --shadow-c: 0,0,0;
  --ink-rgb: 206,226,180;
}
@media (prefers-color-scheme: dark){
  :host(:not([data-theme="light"])){
    --khione-deep:var(--green-ink);
    --shadow-c: 0,0,0;
    --ink-rgb: 206,226,180;
  }
}

*{ box-sizing:border-box; }
:host::after{
  content:"";
  position: fixed;
  inset: 0;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='140' height='140'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='2' stitchTiles='stitch'/%3E%3CfeColorMatrix type='matrix' values='0 0 0 0 0.157  0 0 0 0 0.212  0 0 0 0 0.094  0 0 0 0.05 0'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E");
  mix-blend-mode: multiply;
  pointer-events: none;
  z-index: 0;
}
h1,h2,h3{ font-family: var(--font-display); font-weight: 800; margin:0; text-wrap: balance; color: var(--ink); }
p{ margin:0; }
ul{ margin:0; padding:0; list-style:none; }
button{ font-family: inherit; }
:focus-visible{ outline: 2.5px solid var(--khione-deep); outline-offset: 2px; border-radius: 4px; }
.sr-only{ position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0 0 0 0); }
.icon{ width:1.2em; height:1.2em; stroke:currentColor; fill:none; stroke-width:1.7; stroke-linecap:round; stroke-linejoin:round; flex-shrink:0; }
.tabular{ font-variant-numeric: tabular-nums; }

.wrap{
  position: relative;
  z-index: 1;
  padding-left: max(18px, env(safe-area-inset-left, 0px));
  padding-right: max(18px, env(safe-area-inset-right, 0px));
}

/* ---------- blobs & icon badges ---------- */
.blob{ position:absolute; z-index:0; background: var(--accent-soft); }
.blob-a{ border-radius: 42% 58% 53% 47% / 46% 42% 58% 54%; }
.blob-b{ border-radius: 58% 42% 46% 54% / 54% 58% 42% 46%; }
.blob-c{ border-radius: 38% 62% 60% 40% / 55% 48% 52% 45%; }
.blob-d{ border-radius: 62% 38% 44% 56% / 40% 60% 42% 58%; }

.icon-badge{ position:relative; width:52px; height:52px; display:flex; align-items:center; justify-content:center; flex-shrink:0; }
.icon-badge .blob{ position:absolute; inset:0; background: color-mix(in srgb, var(--khione-green) 24%, var(--card-bg)); box-shadow: 0 6px 14px rgba(var(--shadow-c),.16), 0 20px 34px -14px rgba(var(--shadow-c),.2); }
.icon-badge .icon{ position:relative; width:26px; height:26px; color: var(--khione-deep); stroke-width:1.8; }
.icon-badge.soft .blob{ background: color-mix(in srgb, var(--accent-soft) 45%, var(--card-bg)); }
.icon-badge.soft .icon{ color: var(--accent); }
.icon-badge.blue .blob{ background: color-mix(in srgb, var(--khione-blue) 24%, var(--card-bg)); }
.icon-badge.blue .icon{ color: var(--khione-blue); }
.icon-badge.purple .blob{ background: color-mix(in srgb, var(--khione-purple) 20%, var(--card-bg)); }
.icon-badge.purple .icon{ color: var(--khione-purple); }
.icon-badge.yellow .blob{ background: color-mix(in srgb, var(--khione-yellow) 26%, var(--card-bg)); }
.icon-badge.yellow .icon{ color: var(--khione-yellow); }
.icon-badge.sm{ width:40px; height:40px; }
.icon-badge.sm .icon{ width:20px; height:20px; }
.icon-badge.xs{ width:34px; height:34px; }
.icon-badge.xs .icon{ width:17px; height:17px; }

/* Theme toggle -- lives in the weather card's top-right corner now
   (see .hero-corner), not a separate header band. The old band's only
   other content (a big clock + a condensed weather chip) is redundant
   once the full weather display sits right below it on the same card. */
.theme-toggle{
  position:relative; width:38px; height:38px; flex:0 0 auto;
  border-radius:50%; border:1px solid rgba(var(--ink-rgb),.15);
  background: color-mix(in srgb, var(--accent-soft) 30%, var(--card-bg)); color: var(--accent);
  display:flex; align-items:center; justify-content:center; cursor:pointer;
}
.theme-toggle:hover{ background: color-mix(in srgb, var(--accent-soft) 45%, var(--card-bg)); }
.theme-toggle .icon{ width:18px; height:18px; }

/* ---------- layout: hero column (left) + status rail (right) ---------- */
main{ flex:1 1 auto; display:grid; grid-template-columns: 1.65fr 1fr; gap: 1.4rem; min-height:0; padding-block: calc(1.2rem + var(--menu-room)) 1.2rem; }
.hero-col{ display:flex; flex-direction:column; gap: 1.2rem; min-height:0; }

.card{
  background: var(--card-bg);
  border-radius: 24px;
  padding: 1.1rem 1.3rem;
  box-shadow: 0 3px 8px rgba(var(--shadow-c),.14), 0 22px 40px -18px rgba(var(--shadow-c),.22);
  border: 1px solid rgba(var(--ink-rgb),.06);
  min-width: 0;
  min-height: 0;
  transition: transform .25s ease, box-shadow .25s ease;
}
.card.hoverable:hover{ transform: translateY(-3px); box-shadow: 0 6px 14px rgba(var(--shadow-c),.18), 0 30px 50px -18px rgba(var(--shadow-c),.28); }

/* ---------- hero weather+clothing card ---------- */
.hero-weather-card{ position:relative; overflow:hidden; flex: 1.4 1 0; display:flex; flex-direction:column; justify-content:center; padding: 2rem 2.4rem; }
.hero-corner{ position:absolute; top:1.5rem; right:2rem; display:flex; align-items:center; gap:.7rem; z-index:2; }
/* The weather+clothing content never filled this card's full width on a
   wide display, leaving the right half visibly empty -- splitting it into
   a row gives that space to a vertical list of TODO card titles instead. */
.hero-row{ position:relative; z-index:1; display:flex; align-items:center; gap:2rem; width:100%; }
.hero-weather-left{ flex: 1.4 1 0; min-width:0; }
.hero-todo-col{ flex: .7 1 0; min-width:0; align-self:stretch; display:flex; flex-direction:column; justify-content:center; border-left:1px dashed rgba(var(--ink-rgb),.15); padding-left:1.8rem; }
.hero-todo-head{ font-size:.72rem; font-weight:800; letter-spacing:.04em; color: var(--muted); text-transform:uppercase; margin-bottom:.7rem; }
.hero-todo-list{ list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:.5rem; max-height:280px; overflow:auto; }
.hero-todo-list li{ font-size:.9rem; color: var(--ink); padding-left:.8rem; border-left:2px solid var(--khione-green); }
.hero-todo-empty{ font-size:.85rem; color: var(--muted); font-style:italic; }
.hero-clock{ font-weight:700; font-size:1.15rem; color: var(--muted); }
.weather-main{ display:flex; align-items:center; gap:1.3rem; }
.weather-temp{ font-size: clamp(3rem, 2rem + 4vh, 4.6rem); font-weight:700; color: var(--ink); line-height:1; }
.weather-cond{ font-weight:800; font-family: var(--font-display); font-size:1.3rem; color: var(--khione-deep); margin-top:.2rem; }
.weather-loc{ font-size:.85rem; color: var(--muted); margin-top:.1rem; }
.hero-note{ font-family: var(--font-script); font-size: 1.6rem; color: var(--accent); margin-top:1.2rem; max-width: 34em; }
.weather-stats{ display:flex; gap:1.8rem; margin-top:1.3rem; flex-wrap:wrap; }
.weather-stats b{ font-size:1.1rem; }
.weather-stats b + span{ display:block; font-size:.7rem; color: var(--muted); text-transform:uppercase; letter-spacing:.04em; margin-top:.15rem; }

/* Small moving things behind the weather card's words, as PARTICLE_RECIPE says for each kind of
   weather. The words need a position and z-index of their own, or the particles are drawn over them. */
.weather-particles{ position:absolute; inset:0; overflow:hidden; pointer-events:none; z-index:0; }
.weather-particles .p{ position:absolute; top:-8%; opacity:0; }
.weather-particles .p.rain{ width:2px; height:14px; border-radius:1px; background:linear-gradient(to bottom, transparent, rgba(64,196,219,.55)); animation-name:p-fall; animation-timing-function:linear; animation-iteration-count:infinite; }
.weather-particles .p.snow{ width:5px; height:5px; border-radius:50%; background:rgba(255,255,255,.8); animation-name:p-drift; animation-timing-function:linear; animation-iteration-count:infinite; }
.weather-particles .p.mote{ width:3px; height:3px; border-radius:50%; background:rgba(255,196,110,.55); animation-name:p-rise; animation-timing-function:linear; animation-iteration-count:infinite; }
.weather-particles .p.star{ width:2px; height:2px; border-radius:50%; background:rgba(255,255,255,.85); animation-name:p-twinkle; animation-timing-function:ease-in-out; animation-iteration-count:infinite; }
.weather-particles .p.puff{ width:16px; height:9px; border-radius:50%; background:rgba(224,224,230,.5); animation-name:p-puff; animation-timing-function:ease-in-out; animation-iteration-count:infinite; }
.weather-particles .p.mist{ width:26px; height:14px; border-radius:50%; background:rgba(255,255,255,.3); filter:blur(2px); animation-name:p-puff; animation-timing-function:ease-in-out; animation-iteration-count:infinite; }
.weather-particles .p.flash{ width:3px; height:3px; border-radius:50%; background:rgba(255,250,200,.95); box-shadow:0 0 12px 4px rgba(255,250,200,.55); animation-name:p-flash; animation-timing-function:ease-out; animation-iteration-count:infinite; }
.weather-particles .p.gust{ width:22px; height:2px; border-radius:1px; background:linear-gradient(to right, transparent, rgba(180,210,225,.55)); animation-name:p-gust; animation-timing-function:ease-in; animation-iteration-count:infinite; }
@keyframes p-fall{ 0%{ transform:translateY(0); opacity:0; } 8%{ opacity:1; } 100%{ transform:translateY(120vh); opacity:.2; } }
@keyframes p-drift{ 0%{ transform:translate(0,0); opacity:0; } 10%{ opacity:.85; } 100%{ transform:translate(10px,120vh); opacity:.3; } }
@keyframes p-rise{ 0%{ transform:translate(0,0); opacity:0; } 15%{ opacity:.65; } 100%{ transform:translate(8px,-130%); opacity:0; } }
@keyframes p-twinkle{ 0%,100%{ opacity:.15; } 50%{ opacity:.9; } }
@keyframes p-puff{ 0%{ transform:translateX(-20px); opacity:0; } 15%{ opacity:.55; } 85%{ opacity:.55; } 100%{ transform:translateX(40vw); opacity:0; } }
@keyframes p-flash{ 0%,92%{ opacity:0; } 94%{ opacity:1; } 97%{ opacity:.2; } 100%{ opacity:0; } }
@keyframes p-gust{ 0%{ transform:translate(-30px,0); opacity:0; } 10%{ opacity:.6; } 100%{ transform:translate(70vw,6px); opacity:0; } }
@media (prefers-reduced-motion: reduce){ .weather-particles .p{ animation:none; opacity:.4; } }
/* .hero-corner excluded here on purpose: it already has its own
   position:absolute + z-index:2 at the top of this file, which already
   paints it above the particles. Including it in this list used to
   override that position back to "relative" (same specificity, later in
   the cascade), collapsing it into normal flex flow at the top-left of
   the card instead of floating at the top-right. */
.weather-main, .hero-note, .weather-stats, .clothing-head{ position:relative; z-index:1; }

/* Wind compass -- a small dial next to the wind reading, needle rotated
   to the weather's wind_bearing. */
.wind-stat{ display:flex; align-items:center; gap:.6rem; }
.wind-compass{ width:30px; height:30px; flex:none; }
.wc-ring{ fill:none; stroke:rgba(var(--ink-rgb),.25); stroke-width:1; }
.wc-n{ font-size:6px; fill:var(--muted); text-anchor:middle; }
#wind-needle{ transform-origin:16px 16px; transition:transform .5s ease; }
.wc-needle{ fill:var(--khione-deep); }
.wind-dir{ font-size:.68rem; color:var(--muted); }

.clothing-head{ display:flex; align-items:center; gap:1rem; margin-top:1.4rem; padding-top:1.3rem; border-top:1px dashed rgba(var(--ink-rgb),.18); flex-wrap:wrap; }
.clothing-head h3{ font-size:1.15rem; }
.clothing-sub{ color: var(--muted); font-size:.82rem; margin-top:.15rem; }
.clothing-chips{ display:flex; gap:.5rem; flex-wrap:wrap; margin-left:auto; }

.chip{ font-size:.68rem; font-weight:800; padding:.25rem .65rem; border-radius:999px; background: color-mix(in srgb, var(--khione-green) 20%, var(--card-bg)); color: var(--khione-deep); white-space:nowrap; }
.chip.soft{ background: color-mix(in srgb, var(--accent-soft) 40%, var(--card-bg)); color: var(--accent); }
.chip.blue{ background: color-mix(in srgb, var(--khione-blue) 20%, var(--card-bg)); color: var(--blue-ink); }
.chip.purple{ background: color-mix(in srgb, var(--khione-purple) 18%, var(--card-bg)); color: var(--purple-ink); }
.chip.yellow{ background: color-mix(in srgb, var(--khione-yellow) 22%, var(--card-bg)); color: var(--yellow-ink); }
.chip.urgent{ background: var(--accent); color:var(--on-accent); animation: badgePulse 2.4s ease-in-out infinite; }

/* ---------- news feed ---------- */
.news-card{ flex: 1 1 0; display:flex; flex-direction:column; min-height:0; }
.news-head{ display:flex; align-items:center; justify-content:space-between; gap:.8rem; margin-bottom:.9rem; }
.news-head .ttl{ display:flex; align-items:center; gap:.8rem; }
.feed{ display:flex; flex-direction:column; overflow:auto; }
.feed-item{
  display:flex; gap:.8rem; align-items:flex-start; padding-block:.55rem;
  border-top: 1px dashed rgba(var(--ink-rgb),.18);
  transition: padding-left .2s ease, background .2s ease;
  border-radius: 10px;
  text-decoration:none; color:inherit; cursor:pointer;
}
.feed-item:first-child{ border-top:none; }
.feed-item:hover{ padding-left:.4rem; background: color-mix(in srgb, var(--khione-green) 8%, transparent); }
.feed-dot{ width:8px; height:8px; margin-top:.5rem; flex-shrink:0; background: var(--khione-green); border-radius: 60% 40% 55% 45% / 45% 55% 40% 60%; }
.feed-item.purple .feed-dot{ background: var(--khione-purple); }
.feed-body{ flex:1; min-width:0; }
.feed-headline{ font-size:.92rem; font-weight:600; color: var(--ink); }
.feed-meta{ display:flex; gap:.5rem; align-items:center; margin-top:.3rem; flex-wrap:wrap; }
.feed-meta time{ font-size:.72rem; color: var(--muted); }

/* ---------- status rail (right column) ---------- */
.rail-card{ display:flex; flex-direction:column; min-height:0; overflow:hidden; }
.rail-card > h2{ font-size:1.2rem; margin-bottom: 1.1rem; flex-shrink:0; }
.rail-groups{ flex:1; display:flex; flex-direction:column; justify-content:space-between; min-height:0; gap: .9rem; overflow:auto; }
.rail-group{ display:flex; gap:14px; align-items:flex-start; padding-left:16px; }
.rail-group-head{ font-size:.72rem; font-weight:800; letter-spacing:.04em; color: var(--muted); }
.rail-group-top{ display:flex; justify-content:space-between; align-items:center; margin-bottom:.6rem; gap:.5rem; }
.rail-group-body{ flex:1; min-width:0; }
.rail-group.services{ border-left:3px solid var(--khione-green); }
.rail-group.system{ border-left:3px solid var(--khione-yellow); }
.rail-group.security{ border-left:3px solid var(--khione-purple); }
.rail-group.patching{ border-left:3px solid var(--khione-yellow); }
.rail-group.disks{ border-left:3px solid var(--khione-deep); }
.rail-group.network{ border-left:3px solid var(--khione-blue); }
.rail-group.backup{ border-left:3px solid var(--khione-green); }

.mini-stats{ display:flex; justify-content:space-between; gap:.6rem .9rem; flex-wrap:wrap; margin-bottom:.5rem; }
.mini-stats:last-child{ margin-bottom:0; }
.mini-stat b{ font-size:1.05rem; font-variant-numeric: tabular-nums; display:block; }
.mini-stat span{ font-size:.66rem; color: var(--muted); }
.mini-stat.warn b{ color: var(--yellow-ink); }

.status-dot{ width:9px; height:9px; border-radius:50%; background: var(--khione-green); position:relative; flex-shrink:0; }
.status-dot::after{ content:""; position:absolute; inset:-4px; border-radius:50%; border:1.5px solid var(--khione-green); opacity:.6; animation: pulse 2.2s ease-out infinite; }
@media (prefers-reduced-motion: reduce){ .status-dot::after{ animation:none; } }
.status-dot.off{ background: var(--muted); }
.status-dot.off::after{ display:none; }
.svc-mini{ display:flex; align-items:center; gap:.4rem; }
.svc-mini b{ font-size:.88rem; }
.svc-mini-status{ font-size:.68rem; color: var(--khione-deep); font-weight:800; margin-top:.2rem; }
.svc-mini-status.off{ color: var(--muted); }
.status-dot.bad{ background: var(--khione-red); }
.status-dot.bad::after{ border-color: var(--khione-red); }
.svc-mini-status.bad{ color: var(--khione-red); }

.rail-bar-row{ display:flex; justify-content:space-between; font-size:.8rem; margin-bottom:.3rem; }
.rail-bar{ height:9px; border-radius:999px; background: rgba(var(--ink-rgb),.1); overflow:hidden; margin-bottom:.6rem; }
.rail-bar > span{ display:block; height:100%; border-radius:999px; background: linear-gradient(90deg, var(--khione-green) 0%, var(--khione-deep) 100%); transition: width .4s ease; }
.rail-bar.warm > span{ background: linear-gradient(90deg, var(--khione-yellow) 0%, var(--accent) 100%); }

.rail-history{ font-size:.72rem; color: var(--muted); border-top:1px dashed rgba(var(--ink-rgb),.15); padding-top:.5rem; margin-top:.5rem; }
.rail-history b{ color: var(--khione-deep); }

.smart-pill{ font-size:.6rem; font-weight:800; color: var(--khione-deep); background: color-mix(in srgb, var(--khione-green) 20%, var(--card-bg)); padding:.1rem .4rem; border-radius:999px; white-space:nowrap; }
.smart-pill.warn{ color: var(--yellow-ink); background: color-mix(in srgb, var(--khione-yellow) 22%, var(--card-bg)); }
.smart-pill.fail{ color:var(--on-accent); background: var(--accent); }

.disk-rail-row{ margin-bottom:.55rem; }
.disk-rail-row:last-child{ margin-bottom:0; }
.disk-rail-top{ display:flex; justify-content:space-between; align-items:baseline; font-size:.8rem; margin-bottom:.25rem; gap:.5rem; flex-wrap:wrap; }
.disk-rail-top .path{ font-weight:700; flex-shrink:0; }
.disk-array{ margin:.3rem 0 0; font-size:.76rem; font-weight:700; color: var(--yellow-ink); }
.disk-rail-top .nums{ display:flex; align-items:center; gap:7px; color: var(--muted); font-variant-numeric: tabular-nums; }

/* Dynamic count (lm-sensors/drivetemp can report any number of named
   sensors), so this wraps rather than assuming a fixed set of columns. */
.temp-mini-wrap{ display:flex; flex-wrap:wrap; gap: .5rem 1.3rem; }

.sys-badge{ display:inline-flex; align-items:center; gap:.4rem; background: color-mix(in srgb, var(--khione-yellow) 24%, var(--card-bg)); color: var(--yellow-ink); font-weight:800; font-size:.76rem; padding:.3rem .7rem; border-radius:1rem; }
.sys-badge.urgent{ background: var(--accent); color: var(--on-accent); animation: badgePulse 2.4s ease-in-out infinite; }
@media (prefers-reduced-motion: reduce){ .sys-badge.urgent{ animation:none; } }
@keyframes badgePulse{ 0%,100%{ box-shadow: 0 0 0 0 color-mix(in srgb, var(--accent) 55%, transparent); } 50%{ box-shadow: 0 0 0 6px transparent; } }
.sys-security-detail{ font-size:.72rem; color: var(--accent); font-weight:700; margin-top:.35rem; }

@keyframes pulse{ 0%{ transform:scale(.8); opacity:.7;} 100%{ transform:scale(1.8); opacity:0;} }
@media (prefers-reduced-motion: no-preference){
  .reveal{ animation: riseIn .6s ease both; }
  @keyframes riseIn{ from{ opacity:0; transform: translateY(10px); } to{ opacity:1; transform:none; } }
}

@media (max-width: 1100px){
  main{ grid-template-columns: 1fr; }
  /* Stacked layout: the rail is no longer grid-matched to the hero
     column's height, so .rail-groups's justify-content:space-between
     has no extra space to spread across and the 6 groups cram together
     at their bare .9rem gap. A bigger explicit gap is a floor
     space-between still respects, giving the stacked rail reasonable
     breathing room regardless of how tall the hero column ends up. */
  .rail-groups{ gap: 1.8rem; }
  /* The same for these two. What hides its overflow may shrink to nothing. */
  .hero-weather-card{ flex:none; min-height: 460px; }
  .news-card{ min-height: 340px; }
}
@media (max-width: 500px){
  .hero-weather-card{ padding: 4.2rem 1.5rem 1.4rem; }
  .hero-corner{ top:1rem; right:1.2rem; }
  .hero-row{ flex-direction:column; align-items:stretch; }
  .hero-todo-col{ border-left:none; border-top:1px dashed rgba(var(--ink-rgb),.15); padding-left:0; padding-top:1.2rem; }
}
`;

const PAGE_SHELL_HTML = `
<svg class="sr-only" aria-hidden="true" focusable="false">
  <symbol id="i-cloud-sun" viewBox="0 0 24 24">
    <path d="M16.4 8c.8-1 2.2-1.3 3.4-.7" stroke-linecap="round"/>
    <path d="M19.4 4.7v1.6M22.1 7.2h-1.6M21.5 5.1l-1.1 1.1" stroke-linecap="round"/>
    <path d="M5 15.3c-.2-2.3 1.4-3.8 3.6-3.9.7-2.1 2.6-3.4 4.8-3.2 2.3.2 4 2 4.1 4.2 1.8.3 3 1.8 2.8 3.5-.2 1.7-1.7 2.8-3.5 2.7H8.3c-1.8 0-3.5-1.1-3.3-3.3z"/>
  </symbol>
  <symbol id="i-wind" viewBox="0 0 24 24">
    <path d="M3 9.4h11c1.4.1 2.5-1 2.4-2.4-.1-1.3-1.3-2.1-2.6-1.9-1 .2-1.7.9-1.9 1.8" stroke-linecap="round"/>
    <path d="M3 14h14.3c1.5 0 2.7 1.2 2.6 2.6-.1 1.4-1.4 2.3-2.8 2-1-.2-1.7-1-1.8-1.9" stroke-linecap="round"/>
  </symbol>
  <symbol id="i-droplet" viewBox="0 0 24 24">
    <path d="M12 3.6c2.9 3.6 5.6 7.1 5.5 10.4-.1 3.2-2.5 5.7-5.5 5.7s-5.5-2.5-5.5-5.7c-.1-3.3 2.6-6.8 5.5-10.4z"/>
  </symbol>
  <symbol id="i-jacket" viewBox="0 0 24 24">
    <path d="M8.3 4.3 12 6.6l3.7-2.3 3.1 2.5-2.4 2.6.1 9.7c0 .9-.7 1.6-1.6 1.6H9.1c-.9 0-1.6-.7-1.6-1.6V9.4L5.2 6.8z"/>
    <path d="M12 6.6v12.6" stroke-linecap="round"/>
  </symbol>
  <symbol id="i-umbrella" viewBox="0 0 24 24">
    <path d="M4 11c0-4.4 3.6-8 8-8s8 3.6 8 8H4z"/>
    <path d="M12 11v7.5c0 1-.8 1.8-1.8 1.8-.7 0-1.3-.4-1.6-1" stroke-linecap="round"/>
    <path d="M12 3v1.3" stroke-linecap="round"/>
  </symbol>
  <symbol id="i-coat-rack" viewBox="0 0 24 24">
    <path d="M12 3v16" stroke-linecap="round"/>
    <path d="M7 6.3h10M6 9.3h12" stroke-linecap="round"/>
    <path d="M9 9.3 7.5 16.5h9L15 9.3"/>
    <circle cx="12" cy="19.5" r="1"/>
  </symbol>
  <symbol id="i-tshirt" viewBox="0 0 24 24">
    <path d="M8.5 4.5 4 7l1.8 3L8 9v9.5c0 .6.4 1 1 1h6c.6 0 1-.4 1-1V9l2.2 1L20 7l-4.5-2.5c-.6 1-1.7 1.7-3 1.7s-2.4-.7-3-1.7z"/>
  </symbol>
  <symbol id="i-feed" viewBox="0 0 24 24">
    <path d="M4.3 5.7c3.4-.6 6.9-.6 10.3 0 1.6.3 2.7 1.2 2.7 2.6v9.2c0 .9-.8 1.5-1.7 1.4-3.7-.5-7.6-.5-11.3 0-.9.1-1.7-.5-1.7-1.4V8.3c0-1.4 1.1-2.3 1.7-2.6z"/>
    <path d="M6.4 9.4h7M6.4 12h9.3M6.4 14.5h9.3" stroke-linecap="round"/>
  </symbol>
  <symbol id="i-server" viewBox="0 0 24 24">
    <path d="M4.6 5.6c0-.7.6-1.2 1.4-1.3 4-.3 8-.3 12 0 .8.1 1.4.6 1.4 1.3v3.3c0 .7-.6 1.2-1.4 1.3-4 .3-8 .3-12 0-.8-.1-1.4-.6-1.4-1.3z"/>
    <path d="M4.6 13.1c0-.7.6-1.2 1.4-1.3 4-.3 8-.3 12 0 .8.1 1.4.6 1.4 1.3v3.3c0 .7-.6 1.2-1.4 1.3-4 .3-8 .3-12 0-.8-.1-1.4-.6-1.4-1.3z"/>
    <circle cx="7.3" cy="7.3" r=".55" fill="currentColor" stroke="none"/>
    <circle cx="7.3" cy="14.8" r=".55" fill="currentColor" stroke="none"/>
  </symbol>
  <symbol id="i-chip" viewBox="0 0 24 24">
    <path d="M8.6 8.3c-.3 0-.3 0-.3.3v6.8c0 .3 0 .3.3.3h6.8c.3 0 .3 0 .3-.3V8.6c0-.3 0-.3-.3-.3z"/>
    <path d="M10 8.3V5.6M14 8.3V5.6M10 18.4v-2.7M14 18.4v-2.7M8.3 10H5.6M8.3 14H5.6M18.4 10h-2.7M18.4 14h-2.7" stroke-linecap="round"/>
  </symbol>
  <symbol id="i-disk" viewBox="0 0 24 24">
    <path d="M4.3 12c0-4.3 3.4-7.7 7.7-7.7s7.7 3.4 7.7 7.7-3.4 7.7-7.7 7.7-7.7-3.4-7.7-7.7z"/>
    <path d="M12 10.2c1 0 1.8.8 1.8 1.8s-.8 1.8-1.8 1.8-1.8-.8-1.8-1.8.8-1.8 1.8-1.8z"/>
    <path d="M12 4.3v4.3" stroke-linecap="round"/>
  </symbol>
  <symbol id="i-refresh" viewBox="0 0 24 24">
    <path d="M5.8 12c0-3.4 2.8-6.2 6.2-6.2 2.3 0 4.3 1.2 5.4 3.1" stroke-linecap="round"/>
    <path d="M15.6 5.6l1.8 3.3-3.6.4" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M18.2 12c0 3.4-2.8 6.2-6.2 6.2-2.3 0-4.3-1.2-5.4-3.1" stroke-linecap="round"/>
    <path d="M8.4 18.4l-1.8-3.3 3.6-.4" stroke-linecap="round" stroke-linejoin="round"/>
  </symbol>
  <symbol id="i-sun" viewBox="0 0 24 24">
    <circle cx="12" cy="12" r="4.3"/>
    <path d="M12 3.3v2.1M12 18.6v2.1M4.4 12h2.1M17.5 12h2.1M6.3 6.3l1.5 1.5M16.2 16.2l1.5 1.5M6.3 17.7l1.5-1.5M16.2 7.8l1.5-1.5" stroke-linecap="round"/>
  </symbol>
  <symbol id="i-moon" viewBox="0 0 24 24">
    <path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8Z" stroke-linejoin="round"/>
  </symbol>
  <symbol id="i-shield" viewBox="0 0 24 24">
    <path d="M12 3.8 18.4 6.2v5.6c0 4.4-2.9 7.7-6.4 9-3.5-1.3-6.4-4.6-6.4-9V6.2z" stroke-linejoin="round"/>
    <path d="M9.3 12.1l1.9 1.9 3.5-3.9" stroke-linecap="round" stroke-linejoin="round"/>
  </symbol>
</svg>

<link rel="preconnect" href="https://fonts.gstatic.com">

<main class="wrap">

  <div class="hero-col">
    <div class="card hero-weather-card hoverable reveal">
      <div class="weather-particles" id="weather-particles" aria-hidden="true"></div>
      <div class="hero-corner">
        <span class="hero-clock tabular" id="clock">&nbsp;</span>
        <button id="theme-toggle" class="theme-toggle" type="button" aria-label="Toggle light/dark theme" title="Toggle light/dark theme">
          <svg class="icon" id="theme-toggle-icon" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-moon"></use></svg>
        </button>
      </div>
      <div class="hero-row">
        <div class="hero-weather-left">
          <div class="weather-main">
            <div class="icon-badge" style="width:80px;height:80px;"><div class="blob blob-a"></div><svg class="icon" style="width:42px;height:42px"><use id="weather-icon-use" href="#i-cloud-sun"></use></svg></div>
            <div>
              <div class="weather-temp tabular" id="weather-temp">&mdash;</div>
              <div class="weather-cond" id="weather-cond">&nbsp;</div>
              <div class="weather-loc" id="weather-loc">&nbsp;</div>
            </div>
          </div>
          <p class="hero-note" id="hero-note">&nbsp;</p>
          <div class="weather-stats">
            <div class="wind-stat">
              <div><b class="tabular" id="wstat-wind">&mdash;</b><span>Wind</span></div>
              <svg class="wind-compass" viewBox="0 0 32 32" aria-hidden="true">
                <circle class="wc-ring" cx="16" cy="16" r="13.5"/>
                <text class="wc-n" x="16" y="6.5">N</text>
                <g id="wind-needle"><path class="wc-needle" d="M16 5 L19 17 L16 14.5 L13 17 Z"/></g>
              </svg>
              <span class="wind-dir" id="wind-dir"></span>
            </div>
            <div><b class="tabular" id="wstat-humidity">&mdash;</b><span>Humidity</span></div>
          </div>

          <div class="clothing-head">
            <div class="icon-badge soft sm"><div class="blob blob-c"></div><svg class="icon"><use id="clothing-icon-use" href="#i-jacket"></use></svg></div>
            <div>
              <h3 id="clothing-headline">&nbsp;</h3>
              <p class="clothing-sub" id="clothing-sub">&nbsp;</p>
            </div>
            <div class="clothing-chips" id="clothing-chips"></div>
          </div>
        </div>

        <div class="hero-todo-col">
          <div class="hero-todo-head">TODO</div>
          <ul class="hero-todo-list" id="hero-todo-list"></ul>
        </div>
      </div>
    </div>

    <div class="card news-card reveal">
      <div class="news-head">
        <div class="ttl"><div class="icon-badge sm yellow"><div class="blob blob-d"></div><svg class="icon"><use href="#i-feed"></use></svg></div><h3>News</h3></div>
        <span class="count">Updates hourly</span>
      </div>
      <div class="feed" id="feed-news"></div>
    </div>
  </div>

  <div class="card rail-card reveal">
    <h2>Server &amp; system status</h2>
    <div class="rail-groups">

      <div class="rail-group services">
        <div class="icon-badge xs"><div class="blob blob-a"></div><svg class="icon"><use href="#i-server"></use></svg></div>
        <div class="rail-group-body">
          <div class="rail-group-head">SERVICES</div>
          <div class="mini-stats">
            <div class="svc-mini">
              <span class="status-dot" id="svc-jellyfin-dot"></span>
              <div><b>Jellyfin</b><div class="svc-mini-status" id="svc-jellyfin-status">&mdash;</div></div>
            </div>
            <div class="svc-mini">
              <span class="status-dot" id="svc-cockpit-dot"></span>
              <div><b>Cockpit</b><div class="svc-mini-status" id="svc-cockpit-status">&mdash;</div></div>
            </div>
            <!-- Home Assistant: no sensor needed -- this page only renders
                 at all because HA is up and serving it, so hardcoding
                 "online" here is accurate by construction, not a guess. -->
            <div class="svc-mini">
              <span class="status-dot"></span>
              <div><b>Home Assistant</b><div class="svc-mini-status">ONLINE</div></div>
            </div>
            <div class="svc-mini">
              <span class="status-dot off" id="svc-downloads-dot"></span>
              <div><b>Downloads</b><div class="svc-mini-status off" id="svc-downloads-status">&mdash;</div></div>
            </div>
            <div class="svc-mini">
              <span class="status-dot off" id="svc-vpn-dot"></span>
              <div><b>VPN</b><div class="svc-mini-status off" id="svc-vpn-status">&mdash;</div></div>
            </div>
          </div>
        </div>
      </div>

      <div class="rail-group system">
        <div class="icon-badge xs yellow"><div class="blob blob-d"></div><svg class="icon"><use href="#i-refresh"></use></svg></div>
        <div class="rail-group-body">
          <div class="rail-group-head">SYSTEM</div>
          <div class="rail-bar-row"><span>CPU</span><b class="tabular" id="cpu-pct">&mdash;</b></div>
          <div class="rail-bar"><span id="cpu-bar" style="width:0%"></span></div>
          <div class="rail-bar-row"><span>Memory</span><b class="tabular" id="mem-pct">&mdash;</b></div>
          <div class="rail-bar warm"><span id="mem-bar" style="width:0%"></span></div>
          <div class="mini-stats">
            <div class="mini-stat"><b class="tabular" id="sys-load">&mdash;</b><span id="sys-load-caption">load avg</span></div>
            <div class="mini-stat"><b class="tabular" id="sys-swap">&mdash;</b><span id="sys-swap-caption">swap</span></div>
          </div>
          <div class="rail-group-top" style="margin-bottom:0;">
            <span style="font-size:.78rem;color:var(--muted);" id="sys-uptime-kernel">&mdash;</span>
            <span class="sys-badge" id="sys-badge"><svg class="icon" style="width:.9em;height:.9em"><use href="#i-refresh"></use></svg><span id="sys-updates">&nbsp;</span></span>
          </div>
        </div>
      </div>

      <div class="rail-group security">
        <div class="icon-badge xs purple"><div class="blob blob-c"></div><svg class="icon"><use href="#i-shield"></use></svg></div>
        <div class="rail-group-body">
          <div class="rail-group-top">
            <div class="rail-group-head">SECURITY</div>
            <span class="sys-badge" id="sec-badge"><span id="sec-headline">&nbsp;</span></span>
          </div>
          <div class="mini-stats">
            <div class="mini-stat"><b class="tabular" id="sec-fail2ban">&mdash;</b><span>fail2ban bans</span></div>
            <div class="mini-stat"><b class="tabular" id="sec-crowdsec">&mdash;</b><span>CrowdSec blocks</span></div>
            <div class="mini-stat"><b class="tabular" id="sec-ufw">&mdash;</b><span>ufw rules active</span></div>
          </div>
          <div class="mini-stats">
            <div class="mini-stat" id="sec-auditd-stat"><b class="tabular" id="sec-auditd">&mdash;</b><span>auditd ruleset</span></div>
            <div class="mini-stat" id="sec-outbound-stat"><b class="tabular" id="sec-outbound">&mdash;</b><span>outbound</span></div>
            <div class="mini-stat" id="sec-aide-stat"><b class="tabular" id="sec-aide-next">&mdash;</b><span>AIDE next run</span></div>
          </div>
          <div class="mini-stats">
            <div class="mini-stat" id="sec-quad9-stat"><b class="tabular" id="sec-quad9">&mdash;</b><span>DNS filtering</span></div>
            <div class="mini-stat" id="sec-refused-stat"><b class="tabular" id="sec-refused">&mdash;</b><span>ufw refused · 24h</span></div>
            <div class="mini-stat"><b class="tabular" id="sec-sessions">&mdash;</b><span>active sessions</span></div>
          </div>
          <p class="rail-history" id="sec-history">&nbsp;</p>
        </div>
      </div>

      <div class="rail-group patching">
        <div class="icon-badge xs yellow"><div class="blob blob-b"></div><svg class="icon"><use href="#i-refresh"></use></svg></div>
        <div class="rail-group-body">
          <div class="rail-group-head">PATCHING</div>
          <div class="mini-stats">
            <div class="mini-stat" id="pat-khione-stat"><b class="tabular" id="pat-khione">&mdash;</b><span>Khione</span></div>
            <div class="mini-stat" id="pat-official-stat"><b class="tabular" id="pat-official">&mdash;</b><span>official updates</span></div>
            <div class="mini-stat" id="pat-advisories-stat"><b class="tabular" id="pat-advisories">&mdash;</b><span>security advisories</span></div>
            <div class="mini-stat" id="pat-aur-stat"><b class="tabular" id="pat-aur">&mdash;</b><span>CrowdSec (AUR)</span></div>
            <div class="mini-stat" id="pat-news-stat"><b class="tabular" id="pat-news">&mdash;</b><span>Arch News gate</span></div>
            <div class="mini-stat" id="pat-containers-stat"><b class="tabular" id="pat-containers">&mdash;</b><span>Docker apps</span></div>
          </div>
          <p class="sys-security-detail" id="pat-detail" hidden></p>
          <p class="rail-history" id="pat-history">&nbsp;</p>
        </div>
      </div>

      <div class="rail-group disks">
        <div class="icon-badge xs soft"><div class="blob blob-a"></div><svg class="icon"><use href="#i-disk"></use></svg></div>
        <div class="rail-group-body">
          <div class="rail-group-head">DISKS</div>
          <div id="disk-rail-rows"></div>
        </div>
      </div>

      <div class="rail-group network">
        <div class="icon-badge xs blue"><div class="blob blob-c"></div><svg class="icon"><use href="#i-chip"></use></svg></div>
        <div class="rail-group-body">
          <div class="rail-group-head">NETWORK &amp; TEMPS</div>
          <div class="mini-stats">
            <div class="mini-stat"><b class="tabular" id="net-download">&mdash;</b><span>Mbps down</span></div>
            <div class="mini-stat"><b class="tabular" id="net-upload">&mdash;</b><span>Mbps up</span></div>
            <div class="mini-stat"><b class="tabular" id="net-ping">&mdash;</b><span>ms ping</span></div>
          </div>
          <div class="temp-mini-wrap" id="temp-mini-rows"></div>
        </div>
      </div>

      <div class="rail-group backup">
        <div class="icon-badge xs"><div class="blob blob-b"></div><svg class="icon"><use href="#i-disk"></use></svg></div>
        <div class="rail-group-body">
          <div class="rail-group-top">
            <div class="rail-group-head">OFF-SITE BACKUP</div>
            <span class="sys-badge" id="bak-badge"><span id="bak-headline">&nbsp;</span></span>
          </div>
          <div class="mini-stats">
            <div class="mini-stat"><b class="tabular" id="bak-last">&mdash;</b><span>last run</span></div>
            <div class="mini-stat"><b class="tabular" id="bak-snapshots">&mdash;</b><span>snapshots</span></div>
            <div class="mini-stat"><b class="tabular" id="bak-added">&mdash;</b><span>added</span></div>
          </div>
          <p class="sys-security-detail" id="bak-detail" hidden></p>
        </div>
      </div>

    </div>
  </div>

</main>

`;

// The rest get the cloud with the sun behind it.
const CONDITION_ICON = {
  "clear-night": "i-moon", sunny: "i-sun", windy: "i-wind", "windy-variant": "i-wind",
  rainy: "i-droplet", pouring: "i-droplet", "lightning-rainy": "i-droplet", "snowy-rainy": "i-droplet", hail: "i-droplet",
};

// Which particle, and how many, per condition. Covers every condition
// CONDITION_LABEL above knows about, so nothing falls through to a
// blank card -- cloudy/fog/lightning/windy all get their own treatment
// now, not just the rain/snow/sun/clear-night set this started with.
const PARTICLE_RECIPE = {
  rainy: { cls: "rain", count: 26 },
  pouring: { cls: "rain", count: 40 },
  "lightning-rainy": { cls: "rain", count: 34 },
  snowy: { cls: "snow", count: 22 },
  "snowy-rainy": { cls: "snow", count: 18 },
  hail: { cls: "snow", count: 30 },
  sunny: { cls: "mote", count: 14 },
  "clear-night": { cls: "star", count: 30 },
  cloudy: { cls: "puff", count: 10 },
  partlycloudy: { cls: "puff", count: 5 },
  fog: { cls: "mist", count: 16 },
  lightning: { cls: "flash", count: 6 },
  exceptional: { cls: "flash", count: 8 },
  windy: { cls: "gust", count: 20 },
  "windy-variant": { cls: "gust", count: 20 },
};

function particlesHtml(condition) {
  const recipe = PARTICLE_RECIPE[condition];
  if (!recipe) return "";
  let out = "";
  for (let i = 0; i < recipe.count; i++) {
    const left = (Math.random() * 100).toFixed(1);
    const delay = (Math.random() * 6).toFixed(2);
    const dur = (3 + Math.random() * 4).toFixed(2);
    out += '<span class="p ' + recipe.cls + '" style="left:' + left + '%;animation-delay:-' + delay + 's;animation-duration:' + dur + 's;"></span>';
  }
  return out;
}

// Cardinal direction labels for the wind compass, 16 points at 22.5° each.
const CARDINALS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];

function fmtTemp(value) {
  return value == null || isNaN(value) ? "—" : Math.round(value) + "°C";
}

function greetingPrefix(date) {
  const h = date.getHours();
  if (h < 5) return "Good night";
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

function clampPct(n) {
  n = Number(n);
  if (isNaN(n)) return 0;
  return Math.max(0, Math.min(100, n));
}

function fmtGB(gb, useTb) {
  if (gb == null || isNaN(gb)) return "—";
  return useTb ? (gb / 1000).toFixed(1) + " TB" : Math.round(gb) + " GB";
}

function fmtUntil(epochSeconds) {
  if (epochSeconds == null) return null;
  const diffMin = Math.max(0, Math.round((epochSeconds * 1000 - Date.now()) / 60000));
  if (diffMin < 1) return "due now";
  if (diffMin < 60) return "in " + diffMin + "m";
  const diffH = Math.round(diffMin / 60);
  if (diffH < 24) return "in " + diffH + "h";
  return "in " + Math.round(diffH / 24) + "d";
}

// Extracts the short headline portion of a clothing-recommendation sentence
// — the template sensor's possible phrases (see configuration-snippet.yaml)
// always put the qualifying detail after "(" or "—", e.g.
// "Light jacket or jumper (10°C) — windy, add a layer" -> "Light jacket or jumper".
function clothingHeadline(state) {
  if (!state) return "—";
  return state.split(/[(—]/)[0].trim() || state;
}

// One or two short chips from the same phrases.
function clothingChips(state) {
  if (!state) return [];
  const s = state.toLowerCase();
  const chips = [];
  if (s.includes("umbrella")) chips.push({ text: "Umbrella", cls: "blue" });
  else chips.push({ text: "No brolly needed", cls: "blue" });
  if (s.includes("scarf") || s.includes("heavy coat")) chips.push({ text: "Heavy coat", cls: "soft" });
  else if (s.includes("coat")) chips.push({ text: "Coat", cls: "soft" });
  else if (s.includes("jumper")) chips.push({ text: "Jumper", cls: "" });
  else if (s.includes("long sleeves")) chips.push({ text: "Long sleeves", cls: "" });
  else if (s.includes("t-shirt")) chips.push({ text: "T-shirt weather", cls: "" });
  if (s.includes("windy")) chips.push({ text: "Windy — extra layer", cls: "yellow" });
  return chips;
}

// name-keyword heuristic onto the 3 hand-drawn icons already available
// (CPU/NVMe/Motherboard) -- no new icons needed since sensor.khione_temps
// gives only {name, c, hot}, not an icon.
function tempIconId(name) {
  const n = (name || "").toLowerCase();
  if (n.includes("cpu")) return "i-chip";
  if (n.includes("nvme") || n.includes("disk") || n.includes("ssd") || n.includes("hdd")) return "i-disk";
  return "i-server";
}

function buildFeedHtml(articles) {
  if (!articles.length) {
    return '<div class="feed-item"><div class="feed-body"><p class="feed-headline">No headlines available.</p></div></div>';
  }
  return articles
    .map((a) => {
      const purple = a.tag === "purple" ? " purple" : "";
      const chip = a.chipText ? '<span class="chip ' + a.chipCls + '">' + escapeHtml(a.chipText) + "</span>" : "";
      const link = webLink(a.link);
      const tag = link ? "a" : "div";
      const hrefAttrs = link ? ' href="' + escapeHtml(link) + '" target="_blank" rel="noopener noreferrer"' : "";
      return (
        "<" + tag + ' class="feed-item' + purple + '"' + hrefAttrs + ">" +
        '<span class="feed-dot"></span>' +
        '<div class="feed-body">' +
        '<p class="feed-headline">' + escapeHtml(a.title || "Untitled") + "</p>" +
        '<div class="feed-meta">' + chip + "<time>" + timeAgo(a.pubDate) + "</time></div>" +
        "</div></" + tag + ">"
      );
    })
    .join("");
}

// Three feeds with up to 10 each. The card scrolls.
const NEWS_LIMIT = 20;

function sortByPubDateDesc(articles) {
  return articles.slice().sort((a, b) => (Date.parse(b.pubDate) || 0) - (Date.parse(a.pubDate) || 0));
}

class KhioneHomePanel extends KhionePanel {
  static css = PAGE_CSS;
  static html = PAGE_SHELL_HTML;

  connectedCallback() {
    super.connectedCallback();
    this._scheduleClockTick();
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    clearTimeout(this._clockTimeout);
    this._clockTimeout = null;
  }

  // Waits for the next whole second each time. An interval of a second drifts, and the clock skips.
  _scheduleClockTick() {
    this._renderClock();
    const msToNextSecond = 1000 - new Date().getMilliseconds();
    this._clockTimeout = setTimeout(() => this._scheduleClockTick(), msToNextSecond);
  }

  _start() {
    this._renderClock();
  }

  _renderClock() {
    const root = this._root;
    const clockEl = root.getElementById("clock");
    if (!clockEl) return;
    const now = new Date();
    clockEl.textContent =
      String(now.getHours()).padStart(2, "0") +
      ":" +
      String(now.getMinutes()).padStart(2, "0") +
      ":" +
      String(now.getSeconds()).padStart(2, "0");
  }

  // Maps every live hass value onto the shell painted above. Every
  // attribute read is defended with `??`/guards so a missing entity never
  // throws and blanks the page.
  _renderLiveData() {
    const hass = this._hass;
    if (!hass) return;
    const root = this._root;

    const weather = hass.states["weather.home"];
    const zone = hass.states["zone.home"];
    const clothing = hass.states["sensor.khione_clothing_recommendation"];
    const rssBbc = hass.states["sensor.khione_rss_bbc"];
    const rssLocal = hass.states["sensor.khione_rss_local"];
    // Home Assistant keeps the first name it gave a sensor. Servers from before the feed's name lost
    // its space still have the old one.
    const rssArch = hass.states["sensor.khione_rss_archlinux"] || hass.states["sensor.khione_rss_arch_linux"];
    const jellyfin = hass.states["binary_sensor.khione_jellyfin"];
    const cockpit = hass.states["binary_sensor.khione_cockpit"];
    const downloads = hass.states["sensor.khione_downloads"];
    const containerUpdates = hass.states["sensor.khione_container_updates"];
    const cpu = hass.states["sensor.system_monitor_processor_use"];
    const mem = hass.states["sensor.system_monitor_memory_usage"];
    const disks = hass.states["sensor.khione_disks"];
    const dlSpeed = hass.states["sensor.speedtest_download"];
    const ulSpeed = hass.states["sensor.speedtest_upload"];
    const ping = hass.states["sensor.speedtest_ping"];
    const temps = hass.states["sensor.khione_temps"];
    const system = hass.states["sensor.khione_system"];
    const security = hass.states["sensor.khione_security"];
    const netwatch = hass.states["sensor.khione_netwatch"];
    const patching = hass.states["sensor.khione_patching"];
    const backup = hass.states["sensor.khione_backup"];
    const todoCards = hass.states["sensor.khione_todo_cards"];

    // ---- hero: weather & clothing ----
    const wAttrs = (weather && weather.attributes) || {};
    const condition = weather ? weather.state : null;
    const temp = wAttrs.temperature ?? null;
    const placeName = (zone && zone.attributes && zone.attributes.friendly_name) ?? "—";
    const clothingState = (clothing && clothing.state) || null;

    // Only rebuild the particle field when the condition actually changes
    // -- this runs on every hass update (every few seconds), and
    // re-randomizing on each tick would make them jump.
    if (condition !== this._lastParticleCond) {
      this._lastParticleCond = condition;
      const particleField = root.getElementById("weather-particles");
      if (particleField) particleField.innerHTML = particlesHtml(condition);
    }

    const haveWeather = condition != null && temp != null;
    root.getElementById("hero-note").textContent = haveWeather
      ? greetingPrefix(new Date()) + " — " + conditionLabel(condition) + ", " + fmtTemp(temp) + "."
      : greetingPrefix(new Date()) + " — weather data unavailable.";

    root.getElementById("weather-temp").textContent = fmtTemp(temp);
    root.getElementById("weather-cond").textContent = conditionLabel(condition);
    root.getElementById("weather-icon-use").setAttribute("href", "#" + (CONDITION_ICON[condition] || "i-cloud-sun"));
    root.getElementById("weather-loc").textContent = placeName + (wAttrs.attribution ? " · " + wAttrs.attribution : "");
    const windUnit = wAttrs.wind_speed_unit || "km/h";
    root.getElementById("wstat-wind").textContent = wAttrs.wind_speed != null ? Math.round(wAttrs.wind_speed) + " " + windUnit : "—";
    root.getElementById("wstat-humidity").textContent = wAttrs.humidity != null ? Math.round(wAttrs.humidity) + "%" : "—";
    // Point the compass needle at the real wind_bearing attribute
    // (degrees, 0 = N) -- confirmed present on this HA instance's weather
    // entity, unlike `forecast`.
    const windNeedle = root.getElementById("wind-needle");
    if (windNeedle) {
      windNeedle.style.transform = wAttrs.wind_bearing != null ? "rotate(" + wAttrs.wind_bearing + "deg)" : "rotate(0deg)";
    }
    root.getElementById("wind-dir").textContent = wAttrs.wind_bearing != null ? CARDINALS[Math.round(wAttrs.wind_bearing / 22.5) % 16] : "";

    const todoList = (todoCards && todoCards.attributes && todoCards.attributes.cards) || [];
    root.getElementById("hero-todo-list").innerHTML = todoList.length
      ? todoList.map((c) => "<li>" + escapeHtml(c.title && c.title.trim() ? c.title : "Untitled") + "</li>").join("")
      : '<li class="hero-todo-empty">No notes yet</li>';

    const clothingIconUse = root.getElementById("clothing-icon-use");
    if (clothingIconUse) {
      const mdiIcon = (clothing && clothing.attributes && clothing.attributes.icon) || "";
      const iconMap = { "mdi:umbrella": "i-umbrella", "mdi:coat-rack": "i-coat-rack", "mdi:jacket": "i-jacket", "mdi:tshirt-crew": "i-tshirt" };
      clothingIconUse.setAttribute("href", "#" + (iconMap[mdiIcon] || "i-jacket"));
    }
    root.getElementById("clothing-headline").textContent = clothingHeadline(clothingState);
    root.getElementById("clothing-sub").textContent =
      temp != null ? "Based on " + fmtTemp(temp) + ", " + conditionLabel(condition).toLowerCase() : "—";
    const chips = clothingChips(clothingState);
    root.getElementById("clothing-chips").innerHTML = chips.length
      ? chips.map((c) => '<span class="chip' + (c.cls ? " " + c.cls : "") + '">' + escapeHtml(c.text) + "</span>").join("")
      : '<span class="chip">—</span>';

    // ---- news ----
    const bbcArticles = ((rssBbc && rssBbc.attributes && rssBbc.attributes.articles) || []).map((a) => ({
      title: a && a.title, pubDate: a && a.pubDate, link: a && a.link, chipText: "National", chipCls: "soft",
    }));
    const localArticles = ((rssLocal && rssLocal.attributes && rssLocal.attributes.articles) || []).map((a) => ({
      title: a && a.title, pubDate: a && a.pubDate, link: a && a.link, chipText: "Local", chipCls: "soft",
    }));
    const archArticles = ((rssArch && rssArch.attributes && rssArch.attributes.articles) || []).map((a) => ({
      title: a && a.title, pubDate: a && a.pubDate, link: a && a.link, chipText: "Arch", chipCls: "purple", tag: "purple",
    }));
    const newsFeed = sortByPubDateDesc(bbcArticles.concat(localArticles, archArticles)).slice(0, NEWS_LIMIT);
    root.getElementById("feed-news").innerHTML = buildFeedHtml(newsFeed);

    // ---- services ----
    const renderServiceStatus = (dotEl, textEl, state) => {
      if (!dotEl || !textEl) return;
      if (state == null) {
        dotEl.className = "status-dot off";
        textEl.className = "svc-mini-status off";
        textEl.textContent = "UNKNOWN";
      } else if (state === "on") {
        dotEl.className = "status-dot";
        textEl.className = "svc-mini-status";
        textEl.textContent = "ONLINE";
      } else {
        dotEl.className = "status-dot off";
        textEl.className = "svc-mini-status off";
        textEl.textContent = "OFFLINE";
      }
    };
    renderServiceStatus(root.getElementById("svc-jellyfin-dot"), root.getElementById("svc-jellyfin-status"), jellyfin ? jellyfin.state : null);
    renderServiceStatus(root.getElementById("svc-cockpit-dot"), root.getElementById("svc-cockpit-status"), cockpit ? cockpit.state : null);

    // The download apps and their VPN, from khione-downloads. The VPN tile
    // is green only when the tunnel is up and its address isn't home's.
    const setTile = (name, cls, text, title) => {
      const dot = root.getElementById("svc-" + name + "-dot");
      const label = root.getElementById("svc-" + name + "-status");
      if (!dot || !label) return;
      dot.className = "status-dot" + (cls ? " " + cls : "");
      label.className = "svc-mini-status" + (cls ? " " + cls : "");
      label.textContent = text;
      label.title = title || "";
    };
    const dlAttrs = (downloads && downloads.attributes) || {};
    const dlState = downloads ? downloads.state : null;
    // The collector runs every 5 minutes, so anything older means it stopped.
    const dlFresh = dlAttrs.checked_at != null && Date.now() - dlAttrs.checked_at * 1000 < 15 * 60000;
    const dlDown = Array.isArray(dlAttrs.down) ? dlAttrs.down : [];
    const vpn = dlAttrs.vpn || {};
    if (!dlFresh || !["off", "ok", "down", "vpn"].includes(dlState)) {
      setTile("downloads", "off", "UNKNOWN");
      setTile("vpn", "off", "UNKNOWN");
    } else if (dlState === "off") {
      setTile("downloads", "off", "NOT SET UP", "Run Set Up Downloads from the app menu.");
      setTile("vpn", "off", "NOT SET UP");
    } else {
      const total = Object.keys(dlAttrs.services || {}).length;
      if (dlDown.length === 0) {
        setTile("downloads", "", "ONLINE");
      } else {
        setTile("downloads", "bad", dlDown.length === total ? "OFFLINE" : dlDown.length + " DOWN", "Down: " + dlDown.join(", "));
      }
      if (vpn.protected === true) {
        const where = (vpn.country || "connected").toUpperCase();
        setTile("vpn", "", vpn.port ? where + " · " + vpn.port : where, vpn.port ? "Port " + vpn.port + " forwarded" : "No port forwarded");
      } else if (!vpn.up) {
        setTile("vpn", "bad", "DOWN", "Downloads and searches are paused until the tunnel is back.");
      } else if (vpn.protected === false) {
        setTile("vpn", "bad", "EXPOSED", "The download apps' internet address is your home's.");
      } else {
        setTile("vpn", "off", "UNCHECKED", "Couldn't look up your home's address to compare.");
      }
    }

    // ---- system ----
    const cpuNum = cpu && cpu.state != null ? parseFloat(cpu.state) : NaN;
    const memNum = mem && mem.state != null ? parseFloat(mem.state) : NaN;
    root.getElementById("cpu-pct").textContent = isNaN(cpuNum) ? "—" : Math.round(clampPct(cpuNum)) + "%";
    root.getElementById("cpu-bar").style.width = clampPct(cpuNum) + "%";
    root.getElementById("mem-pct").textContent = isNaN(memNum) ? "—" : Math.round(clampPct(memNum)) + "%";
    root.getElementById("mem-bar").style.width = clampPct(memNum) + "%";

    const sysAttrs = (system && system.attributes) || {};
    root.getElementById("sys-load").textContent = sysAttrs.load1 != null ? sysAttrs.load1.toFixed(2) : "—";
    root.getElementById("sys-load-caption").textContent =
      sysAttrs.load5 != null && sysAttrs.load15 != null
        ? "load 1m · " + sysAttrs.load5.toFixed(2) + "/" + sysAttrs.load15.toFixed(2) + " (5/15m)"
        : "load avg";
    const swapTotal = Number(sysAttrs.swap_total_gb) || 0;
    const swapUsed = Number(sysAttrs.swap_used_gb) || 0;
    root.getElementById("sys-swap").textContent = swapTotal > 0 ? Math.round((swapUsed / swapTotal) * 100) + "%" : "—";
    root.getElementById("sys-swap-caption").textContent =
      swapTotal > 0 ? "swap · " + fmtGB(swapUsed, false) + " / " + fmtGB(swapTotal, false) : "no swap";

    const securityCount = Number(sysAttrs.security_updates) || 0;
    const securityDetail = Array.isArray(sysAttrs.security_detail) ? sysAttrs.security_detail : [];
    root.getElementById("sys-uptime-kernel").textContent = (sysAttrs.uptime ?? "—") + " · " + (sysAttrs.kernel ?? "—");
    root.getElementById("sys-updates").textContent = (system && system.state != null ? system.state : "—") + " updates";

    // ---- security ----
    const secAttrs = (security && security.attributes) || {};
    const sysAttrs2 = (system && system.attributes) || {};
    const patAttrs2 = (patching && patching.attributes) || {};
    const netAttrs = (netwatch && netwatch.attributes) || {};
    const bannedIps = Number(secAttrs.banned_ips) || 0;
    const csDecisions = Number(secAttrs.crowdsec_decisions) || 0;
    const aideStatus = secAttrs.aide_status || "unknown";
    const auditdActive = secAttrs.auditd_active === true;
    const auditdImmutable = secAttrs.auditd_immutable === true;
    const unusualOutbound = Number(netAttrs.unusual_outbound) || 0;
    const unusualDetail = Array.isArray(netAttrs.unusual_detail) ? netAttrs.unusual_detail : [];

    const secBadge = root.getElementById("sec-badge");
    const { critical: secUrgent, reason: secUrgentReason } = computeCritical(secAttrs, sysAttrs2, patAttrs2, netAttrs);
    if (secUrgent) {
      secBadge.classList.add("urgent");
      root.getElementById("sec-headline").textContent = secUrgentReason;
    } else {
      secBadge.classList.remove("urgent");
      const totalBlocked = bannedIps + csDecisions;
      root.getElementById("sec-headline").textContent = totalBlocked > 0
        ? totalBlocked + " threat" + (totalBlocked === 1 ? "" : "s") + " blocked"
        : "All clear";
    }
    root.getElementById("sec-fail2ban").textContent = bannedIps;
    root.getElementById("sec-crowdsec").textContent = csDecisions;
    root.getElementById("sec-ufw").textContent = secAttrs.ufw_rules ?? "—";
    root.getElementById("sec-auditd").textContent = auditdActive ? (auditdImmutable ? "locked" : "active") : "down";
    root.getElementById("sec-auditd-stat").className = "mini-stat" + (auditdActive ? "" : " warn");
    root.getElementById("sec-outbound").textContent = unusualOutbound > 0 ? unusualOutbound + " unusual" : "normal";
    root.getElementById("sec-outbound-stat").className = "mini-stat" + (unusualOutbound > 0 ? " warn" : "");
    const aideNextText = aideStatus === "changes_detected" ? "review" : aideStatus === "failed" ? "failed" : (fmtUntil(secAttrs.aide_next_run) || "—");
    root.getElementById("sec-aide-next").textContent = aideNextText;
    root.getElementById("sec-aide-stat").className = "mini-stat" + (aideStatus === "changes_detected" || aideStatus === "failed" ? " warn" : "");
    root.getElementById("sec-quad9").textContent = secAttrs.quad9_active === true ? "Quad9" : "off";
    root.getElementById("sec-quad9-stat").className = "mini-stat" + (secAttrs.quad9_active === true ? "" : " warn");
    const refused = ((hass.states["sensor.khione_netnoise"] || {}).attributes || {}).refused;
    root.getElementById("sec-refused").textContent = refused ? refused.day.toLocaleString("en-GB") : "—";
    root.getElementById("sec-refused-stat").title = refused
      ? refused.total.toLocaleString("en-GB") + " since " +
        new Date(refused.since * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" }) +
        ". Your own network's chatter counts too."
      : "";
    root.getElementById("sec-sessions").textContent = secAttrs.active_sessions ?? "—";

    const secHistoryEl = root.getElementById("sec-history");
    if (secAttrs.last_ban_jail && secAttrs.last_ban_time != null) {
      secHistoryEl.innerHTML = "Last ban: <b>" + escapeHtml(secAttrs.last_ban_jail) + " jail</b>, " + fmtAgo(secAttrs.last_ban_time);
    } else if (unusualDetail[0]) {
      const first = unusualDetail[0];
      secHistoryEl.textContent = "Unusual: " + first.process + " → " + first.remote_ip + ":" + first.remote_port;
    } else {
      secHistoryEl.textContent = "No bans recorded yet.";
    }

    // ---- patching ----
    const patAttrs = (patching && patching.attributes) || {};
    root.getElementById("pat-khione").textContent =
      patAttrs.khione_new ? patAttrs.khione_new + " is out" : patAttrs.khione_version || "—";
    const patKhioneStat = root.getElementById("pat-khione-stat");
    patKhioneStat.className = "mini-stat" + (patAttrs.khione_new ? " warn" : "");
    patKhioneStat.title = patAttrs.khione_new ? "To install it, open Khione Updates on the Server." : "";
    root.getElementById("pat-official").textContent = patAttrs.restart_needed ? "restart" : sysAttrs.updates ?? "—";
    const patOfficialStat = root.getElementById("pat-official-stat");
    patOfficialStat.className = "mini-stat" + (patAttrs.restart_needed ? " warn" : "");
    patOfficialStat.title = patAttrs.restart_needed ? "There's a new kernel. Restart the Server when it suits you." : "";
    root.getElementById("pat-advisories").textContent = securityCount;
    const patAdvisoriesStat = root.getElementById("pat-advisories-stat");
    const patDetailEl = root.getElementById("pat-detail");
    if (securityCount > 0) {
      patAdvisoriesStat.className = "mini-stat warn";
      const first = securityDetail[0];
      patDetailEl.hidden = false;
      patDetailEl.textContent = first
        ? first.package + ": " + (first.severity || "High") + " risk" + (first.cve ? " (" + first.cve + ")" : "") +
          (securityCount > 1 ? " — +" + (securityCount - 1) + " more" : "")
        : "Run pacman to apply a known security fix.";
    } else {
      patAdvisoriesStat.className = "mini-stat";
      patDetailEl.hidden = true;
    }
    const aurUpdates = Number(patAttrs.aur_updates) || 0;
    root.getElementById("pat-aur").textContent = aurUpdates > 0 ? aurUpdates + " update" + (aurUpdates === 1 ? "" : "s") : "current";
    root.getElementById("pat-aur-stat").className = "mini-stat" + (aurUpdates > 0 ? " warn" : "");
    const newsUnread = Number(patAttrs.news_unread) || 0;
    root.getElementById("pat-news").textContent = newsUnread > 0 ? newsUnread + " unread" : "read";
    root.getElementById("pat-news-stat").className = "mini-stat" + (newsUnread > 0 ? " warn" : "");
    // Nightly Docker image updates (khione-containers-update).
    const cuAttrs = (containerUpdates && containerUpdates.attributes) || {};
    const cuResult = containerUpdates ? containerUpdates.state : null;
    const cuStacks = Array.isArray(cuAttrs.stacks) ? cuAttrs.stacks : [];
    root.getElementById("pat-containers").textContent =
      { updated: "updated", current: "current", failed: "failed" }[cuResult] || "—";
    const cuStat = root.getElementById("pat-containers-stat");
    cuStat.className = "mini-stat" + (cuResult === "failed" ? " warn" : "");
    const cuAgo = fmtAgo(cuAttrs.ran_at);
    cuStat.title = [cuAgo ? "Last run " + cuAgo : "Not run yet"].concat(
      cuStacks.filter((s) => s && (s.error || (s.updated && s.updated.length)))
        .map((s) => s.name + ": " + (s.result === "failed" ? s.error : (s.updated || []).join(", ") || s.error))
    ).join("\n");

    const patHistoryEl = root.getElementById("pat-history");
    const lastSyncText = fmtAgo(patAttrs.last_sync);
    const nextRunText = fmtUntil(patAttrs.next_run);
    patHistoryEl.innerHTML =
      "Last sync: <b>" + (lastSyncText || "never") + "</b>" + (nextRunText ? " · next " + nextRunText : "");

    // ---- backup ----
    const bakAttrs = (backup && backup.attributes) || {};
    const bakDetailEl = root.getElementById("bak-detail");
    const bakSays = bakAttrs.configured === false ? "not set up"
      : bakAttrs.success === false ? "failed"
      : bakAttrs.success !== true ? "unknown"
      // It runs every night.
      : bakAttrs.last_run_finished > Date.now() / 1000 - 2 * 86400 ? "ok" : "too old";
    const bakWrong = bakSays === "failed" || bakSays === "too old";
    root.getElementById("bak-badge").classList.toggle("urgent", bakWrong);
    root.getElementById("bak-headline").textContent = bakSays;
    bakDetailEl.hidden = !bakWrong;
    bakDetailEl.textContent = (bakSays === "failed" && bakAttrs.output_tail) || "Check the khione-backup service log.";
    root.getElementById("bak-last").textContent = fmtAgo(bakAttrs.last_run_finished) || "—";
    root.getElementById("bak-snapshots").textContent = bakAttrs.total_snapshots ?? "—";
    root.getElementById("bak-added").textContent = bakAttrs.data_added_mb != null ? Math.round(bakAttrs.data_added_mb) + " MB" : "—";

    // ---- disks ----
    const diskRows = (disks && disks.attributes && disks.attributes.disks) || [];
    root.getElementById("disk-rail-rows").innerHTML = diskRows.length
      ? diskRows
          .map((d) => {
            const pct = clampPct(d && d.percent);
            const useTb = (d && d.total_gb) >= 1000;
            const pctText = d && d.percent != null ? Math.round(d.percent) : "—";
            const smart = d && d.smart;
            let smartHtml = "";
            if (smart && smart.healthy === true) {
              smartHtml = '<span class="smart-pill">SMART OK</span>';
            } else if (smart && smart.healthy === false) {
              smartHtml = '<span class="smart-pill fail">' + smart.healthy_count + "/" + smart.disk_count + ' SMART OK</span>';
            }
            // A drive that dropped out isn't among those SMART was asked about.
            const array = d && d.array;
            let arrayHtml = "";
            if (array && array.missing > 0) {
              const left = array.drives - array.missing;
              const one = array.missing === 1;
              smartHtml = '<span class="smart-pill fail">' + left + " of " + array.drives + " drives</span>";
              arrayHtml = '<p class="disk-array">' + (array.rebuilt != null
                ? "Rebuilding onto a new drive: " + array.rebuilt + "% done."
                : (one ? "A drive is" : array.missing + " drives are") + " missing. Replace " + (one ? "it" : "them") + " before another one fails.") + "</p>";
            }
            const warm = pct >= 90 ? " warm" : "";
            return (
              '<div class="disk-rail-row">' +
              '<div class="disk-rail-top"><span class="path">' + escapeHtml((d && d.path) || "—") + "</span>" +
              '<span class="nums">' + fmtGB(d && d.used_gb, useTb) + " / " + fmtGB(d && d.total_gb, useTb) + " · " + pctText + "%" + smartHtml + "</span></div>" +
              '<div class="rail-bar' + warm + '"><span style="width:' + pct + '%"></span></div>' +
              arrayHtml +
              "</div>"
            );
          })
          .join("")
      : '<p style="color:var(--muted);font-size:.85rem;">No disk data available.</p>';

    // ---- internet speed ----
    root.getElementById("net-download").textContent = (dlSpeed && dlSpeed.state) ?? "—";
    root.getElementById("net-upload").textContent = (ulSpeed && ulSpeed.state) ?? "—";
    root.getElementById("net-ping").textContent = (ping && ping.state) ?? "—";

    // ---- temperatures ----
    const tempRows = (temps && temps.attributes && temps.attributes.temps) || [];
    root.getElementById("temp-mini-rows").innerHTML = tempRows.length
      ? tempRows
          .map((t) => {
            const iconId = tempIconId(t && t.name);
            const cText = t && t.c != null ? Math.round(t.c) + "°C" : "—";
            const hot = t && t.hot;
            return (
              '<div class="mini-stat' + (hot ? " warn" : "") + '">' +
              '<b class="tabular"><svg class="icon" style="width:.8em;height:.8em;vertical-align:-1px"><use href="#' + iconId + '"></use></svg> ' + cText + "</b>" +
              "<span>" + escapeHtml((t && t.name) || "—") + "</span>" +
              "</div>"
            );
          })
          .join("")
      : '<p style="color:var(--muted);font-size:.85rem;">No sensor data available.</p>';
  }
}

customElements.define("khione-home-panel", KhioneHomePanel);
