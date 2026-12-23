// Khione Mocha for Seerr. Runs inside Seerr's container each time it starts (post_start in
// the compose file).
//
// Seerr's stylesheets hold fixed Tailwind colours instead of named ones, so there is nothing
// to override from outside: this rewrites the files, swapping each Tailwind colour for its
// Catppuccin Mocha partner. Every file is rewritten from an untouched copy, so running again
// (or running a newer version of this) gives the same result as a fresh container.
//
// Colours are only colours: whatever goes wrong here, Seerr keeps running.
// Usage: node seerr.mjs [stylesheet folder] [folder for the untouched copies]

import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const dir = process.argv[2] ?? "/app/.next/static/chunks";
const originals = process.argv[3] ?? "/tmp/khione-theme";

// Exact Catppuccin Mocha, https://catppuccin.com/palette
const mocha = {
  pink: "f5c2e7", mauve: "cba6f7", red: "f38ba8", maroon: "eba0ac", peach: "fab387",
  yellow: "f9e2af", green: "a6e3a1", teal: "94e2d5", sky: "89dceb", sapphire: "74c7ec",
  blue: "89b4fa", lavender: "b4befe", text: "cdd6f4", subtext1: "bac2de", subtext0: "a6adc8",
  overlay1: "7f849c", overlay0: "6c7086", surface2: "585b70", surface1: "45475a",
  surface0: "313244", base: "1e1e2e", mantle: "181825", crust: "11111b",
};

// Tailwind's greys (gray, then neutral and slate). What a grey turns into depends on whether it's text, a fill or a line.
const gray = {
  "f9fafb": { text: "text", fill: "text", line: "text" },
  "f3f4f6": { text: "text", fill: "text", line: "subtext0" },
  "e5e7eb": { text: "text", fill: "subtext1", line: "surface1" },
  "d1d5db": { text: "subtext1", fill: "subtext1", line: "overlay0" },
  "9ca3af": { text: "subtext0", fill: "overlay1", line: "overlay0" },
  "6b7280": { text: "overlay1", fill: "surface2", line: "surface2" },
  "4b5563": { text: "overlay0", fill: "surface2", line: "surface2" },
  "374151": { text: "surface1", fill: "surface1", line: "surface1" },
  "1f2937": { text: "crust", fill: "surface0", line: "surface0" },
  "131928": { text: "crust", fill: "crust", line: "crust" },
  "111827": { text: "crust", fill: "base", line: "surface0" },
  "e5e5e5": { text: "text", fill: "subtext1", line: "surface1" },
  "262626": { text: "crust", fill: "surface0", line: "surface0" },
  "475569": { text: "overlay0", fill: "surface2", line: "surface2" },
  "1e293b": { text: "crust", fill: "surface0", line: "surface0" },
};

// Tailwind's coloured families: shades 100 to 600 become the Mocha colour, 700 (Seerr's
// hovered and pressed buttons) its neighbour, and 800 to 900 a dark tint of it.
const families = [
  ["red", "maroon", "fee2e2 fecaca fca5a5 f87171 ef4444 dc2626", "b91c1c", "991b1b 7f1d1d"],
  ["red", "maroon", "ffe4e6 fecdd3 fda4af fb7185 f43f5e e11d48", "be123c", "9f1239 881337"],
  ["peach", "yellow", "ffedd5 fed7aa fdba74 fb923c f97316 ea580c", "c2410c", "9a3412 7c2d12"],
  ["peach", "yellow", "fef3c7 fde68a fcd34d fbbf24 f59e0b d97706", "b45309", "92400e 78350f"],
  ["yellow", "peach", "fef9c3 fef08a fde047 facc15 eab308 ca8a04", "a16207", "854d0e 713f12"],
  ["green", "teal", "ecfccb d9f99d bef264 a3e635 84cc16 65a30d", "4d7c0f", "3f6212 365314"],
  ["green", "teal", "dcfce7 bbf7d0 86efac 4ade80 22c55e 16a34a", "15803d", "166534 14532d"],
  ["green", "teal", "d1fae5 a7f3d0 6ee7b7 34d399 10b981 059669", "047857", "065f46 064e3b"],
  ["teal", "green", "ccfbf1 99f6e4 5eead4 2dd4bf 14b8a6 0d9488", "0f766e", "115e59 134e4a"],
  ["sky", "sapphire", "cffafe a5f3fc 67e8f9 22d3ee 06b6d4 0891b2", "0e7490", "155e75 164e63"],
  ["sapphire", "sky", "e0f2fe bae6fd 7dd3fc 38bdf8 0ea5e9 0284c7", "0369a1", "075985 0c4a6e"],
  ["blue", "sapphire", "dbeafe bfdbfe 93c5fd 60a5fa 3b82f6 2563eb", "1d4ed8", "1e40af 1e3a8a"],
  ["mauve", "lavender", "e0e7ff c7d2fe a5b4fc 818cf8 6366f1 4f46e5", "4338ca", "3730a3 312e81"],
  ["lavender", "mauve", "ede9fe ddd6fe c4b5fd a78bfa 8b5cf6 7c3aed", "6d28d9", "5b21b6 4c1d95"],
  ["mauve", "lavender", "f3e8ff e9d5ff d8b4fe c084fc a855f7 9333ea", "7e22ce", "6b21a8 581c87"],
  ["pink", "mauve", "fae8ff f5d0fe f0abfc e879f9 d946ef c026d3", "a21caf", "86198f 701a75"],
  ["pink", "mauve", "fce7f3 fbcfe8 f9a8d4 f472b6 ec4899 db2777", "be185d", "9d174d 831843"],
];

const triple = (hex) => [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16));
const hex = (rgb) => rgb.map((n) => Math.round(n).toString(16).padStart(2, "0")).join("");
const tint = (name) => {
  const [colour, base] = [triple(mocha[name]), triple(mocha.base)];
  return hex(base.map((b, i) => b + (colour[i] - b) * 0.25));
};

const colours = new Map();
const strong = new Set(); // shades 400 to 700, the ones used as solid fills
for (const [name, neighbour, shades, pressed, dark] of families) {
  for (const s of shades.split(" ")) colours.set(s, mocha[name]);
  for (const s of [...shades.split(" ").slice(3), pressed]) strong.add(s);
  colours.set(pressed, mocha[neighbour]);
  for (const s of dark.split(" ")) colours.set(s, tint(name));
}

// What a colour is for, going by the property it's set on.
const use = (property) =>
  /border|outline|divide|ring|shadow/.test(property) ? "line"
    : /background|gradient|scrollbar/.test(property) ? "fill" : "text";

const swap = (colour, property) => {
  if (gray[colour]) return mocha[gray[colour][use(property)]];
  if (colour === "ffffff" && use(property) === "text") return mocha.text;
  return colours.get(colour);
};

export const recolour = (css) =>
  css.replace(/([\w-]+):([^:;{}]*(?:#[0-9a-f]{3}|rgba?\()[^;{}]*)/gi, (whole, property, value) => {
    const changed = value
      .replace(/#([0-9a-f]{6})([0-9a-f]{2})?\b/gi, (was, c, alpha = "") => {
        const now = swap(c.toLowerCase(), property);
        return now ? `#${now}${alpha}` : was;
      })
      .replace(/#fff\b/gi, () => (use(property) === "text" ? `#${mocha.text}` : "#fff"))
      .replace(/rgb(a?)\((\d+)([ ,]+)(\d+)[ ,]+(\d+)/g, (was, a, r, gap, g, b) => {
        const now = swap(hex([+r, +g, +b]), property);
        return now ? `rgb${a}(${triple(now).join(gap)}` : was;
      });
    return `${property}:${changed}`;
  });

// Every class that fills with a coloured family, unless the fill is faint: with the fills now
// pale, the text on them has to be dark.
const fills = (css) => {
  const found = [];
  for (const [, selector, body] of css.matchAll(/(?<=^|[},])(\.(?:\\.|[\w-])+(?::hover|:focus|:active)?)\{([^{}]*)\}/g)) {
    const fill = body.match(/(?:background-color|--tw-gradient-from):(?:rgba?\((\d+) (\d+) (\d+)|#([0-9a-f]{6})([0-9a-f]{2})?)/i);
    if (!fill || /background-clip:text/.test(body)) continue; // a gradient as the letters themselves
    const colour = fill[4]?.toLowerCase() ?? hex(fill.slice(1, 4).map(Number));
    const faint = parseInt(fill[5] ?? "ff", 16) < 0x99;
    if (strong.has(colour) && !faint) found.push(selector);
  }
  return found.join(",");
};

// The fades over backdrops and posters are written into the pages, so match them there:
// [as written, colour, first alpha, last alpha, where the last one starts]
const fades = [
  ["180deg, rgba(17, 24, 39, 0.47)", "base", "78", "ff", 100],
  ["135deg, rgba(17, 24, 39, 0.47)", "base", "78", "ff", 75],
  ["180deg, rgba(45, 55, 72, 0.47)", "base", "78", "ff", 100],
  ["180deg, rgba(45, 55, 72, 0.4)", "surface0", "66", "e6", 100],
  ["180deg, rgba(31, 41, 55, 0.47)", "surface0", "78", "cc", 100],
  ["180deg, rgba(31, 41, 55, 0.75)", "surface0", "bf", "ff", 100],
  ["90deg, rgba(31, 41, 55, 0.47)", "surface0", "78", "ff", 100],
].map(([written, colour, from, to, end]) => {
  const [angle, c] = [written.split(",")[0], mocha[colour]];
  // Browsers leave out 180deg, the default, when they write a style back.
  const as = [written, ...(angle === "180deg" ? [`linear-gradient(${written.slice(8)}`] : [])];
  return `${as.map((w) => `[style*="${w}"]`).join(",")}{background-image:linear-gradient(${angle},#${c}${from} 0%,#${c}${to} ${end}%)!important}`;
}).join("\n");

const extra = (css) => {
  const [on, faint] = [fills(css), [10, 20, 25, 30, 40, 50].map((n) => `.bg-opacity-${n}`).join(",")];
  return `
/* Khione Mocha */
:root{color-scheme:dark}
:is(${on}):not(${faint},.text-transparent),button.input-action{color:#${mocha.crust}!important}
:is(${on}):not(${faint}) :is(.text-white,.text-gray-100,.text-gray-200){color:#${mocha.crust}!important}
[type=checkbox]:not(:checked),[type=radio]:not(:checked){background-color:#${mocha.surface0}!important;border-color:#${mocha.surface2}!important}
${fades}
`;
};

const main = () => {
  mkdirSync(originals, { recursive: true });
  let done = 0;
  for (const name of readdirSync(dir).filter((f) => f.endsWith(".css"))) {
    const original = join(originals, name);
    if (!existsSync(original)) copyFileSync(join(dir, name), original);
    const css = readFileSync(original, "utf8");
    const app = css.includes("--tw-"); // the other file is flags, which keep their colours
    writeFileSync(join(dir, name), app ? recolour(css).replace(/(fill|stroke)='white'/g, `$1='%23${mocha.crust}'`) + extra(css) : css);
    done += 1;
  }
  console.log(`Khione Mocha: recoloured ${done} of Seerr's stylesheets`);
};

try {
  main();
} catch (error) {
  console.log(`Khione Mocha: left Seerr's colours alone (${error.message})`);
}
