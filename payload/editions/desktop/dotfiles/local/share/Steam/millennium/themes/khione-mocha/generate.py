#!/usr/bin/env python3
"""Generate Catppuccin Mocha recolour CSS from Steam's own stylesheets.

Every Steam rule that sets a colour is re-emitted with the same selector (plus a
specificity bump so it beats Steam's rules regardless of load order) and the
colour snapped to the exact Catppuccin Mocha palette.

    python3 -I generate.py client               # Steam client UI -> client.css
    python3 -I generate.py web                  # downloads store-urls.txt / community-urls.txt
                                                #   -> store.css / community.css
    python3 -I generate.py analyze <css files>  # print most-used colours + mapping
"""
import gzip
import math
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
STEAMUI_CSS = Path.home() / ".local/share/Steam/steamui/css"

# Catppuccin Mocha, exact palette only (https://catppuccin.com/palette). Accent is mauve, as in
# Khione's Discord and Jellyfin themes; accent fills get crust text like every Catppuccin port.
NEUTRALS = ["#11111b", "#181825", "#1e1e2e", "#313244", "#45475a", "#585b70",
            "#6c7086", "#7f849c", "#9399b2", "#a6adc8", "#bac2de", "#cdd6f4"]
ACCENT, ON_ACCENT = "#cba6f7", "#11111b"
HUE_ACCENTS = [  # (OKLCH hue upper bound, Mocha colour) - Steam's blues become the accent
    (40, "#f38ba8"), (75, "#fab387"), (110, "#f9e2af"), (165, "#a6e3a1"),
    (200, "#94e2d5"), (320, ACCENT), (345, "#f5c2e7"), (361, "#f38ba8"),
]
ACCENT_HEXES = {c for _, c in HUE_ACCENTS}
# weaker or darker colours become plain Mocha surfaces. Muted blues (C 0.06-0.085) mean different
# things by role: as backgrounds they are panels (#417a9b, rgb(43,82,128)) -> surfaces; as text/icons
# they are meaning (online status #4c91ac, links) -> accent
MIN_CHROMA, MIN_CHROMA_BG, MIN_ACCENT_L = 0.06, 0.085, 0.40
BUMP = ":not(#\\#)"  # matches everything, adds ID-level specificity

NAMED = {"white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0), "green": (0, 128, 0),
         "blue": (0, 0, 255), "yellow": (255, 255, 0), "orange": (255, 165, 0), "gray": (128, 128, 128),
         "grey": (128, 128, 128), "silver": (192, 192, 192), "lime": (0, 255, 0), "aqua": (0, 255, 255),
         "cyan": (0, 255, 255), "magenta": (255, 0, 255), "fuchsia": (255, 0, 255), "pink": (255, 192, 203),
         "purple": (128, 0, 128), "navy": (0, 0, 128), "teal": (0, 128, 128), "gold": (255, 215, 0),
         "darkgray": (169, 169, 169), "darkgrey": (169, 169, 169), "lightgray": (211, 211, 211),
         "lightgrey": (211, 211, 211), "dimgray": (105, 105, 105), "dimgrey": (105, 105, 105),
         "whitesmoke": (245, 245, 245), "gainsboro": (220, 220, 220)}
COLOR_PROP = re.compile(r"^(--|color$|background|border|outline|fill$|stroke$|caret-color|text-decoration|"
                        r"box-shadow|text-shadow|column-rule|scrollbar-color|accent-color|-webkit-text-fill|"
                        r"-webkit-text-stroke|-webkit-tap-highlight|-webkit-box-shadow|filter$|stop-color|flood-color)")


# ---------- colour maths (OKLab) ----------
def _lin(c):
    c /= 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def to_lab(rgb):
    r, g, b = (_lin(v) for v in rgb)
    l = math.copysign(abs(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3), 1)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


NEUTRAL_LABS = [to_lab(hexrgb(h)) for h in NEUTRALS]
L_CRUST, L_TEXT = NEUTRAL_LABS[0][0], NEUTRAL_LABS[-1][0]


def map_rgb(rgb, alpha=1.0, glyph=False, bg=False):
    """Snap a Steam colour to the Mocha palette. glyph: SVG fill/stroke; bg: a background colour."""
    L, a, b = to_lab(rgb)
    C = math.hypot(a, b)
    if alpha < 1 and L < 0.12 and C < 0.04:
        return tuple(rgb)  # translucent black shadows/scrims stay black
    if glyph and L >= 0.88 and 0.035 <= C < 0.12:
        return hexrgb(ON_ACCENT)  # Steam's pale same-hue icon tint on a coloured button (play ▶)
    if C >= (MIN_CHROMA_BG if bg else MIN_CHROMA) and L >= MIN_ACCENT_L:
        hue = math.degrees(math.atan2(b, a)) % 360
        return hexrgb(next(c for bound, c in HUE_ACCENTS if hue < bound))
    # surfaces/text: compress Steam's [crust..white] lightness onto Mocha's [crust..text] and snap
    Ln = L_CRUST + max(L - L_CRUST, 0) * (L_TEXT - L_CRUST) / (1 - L_CRUST)
    return hexrgb(NEUTRALS[min(range(len(NEUTRALS)), key=lambda i: abs(NEUTRAL_LABS[i][0] - Ln))])


# ---------- CSS colour token parsing ----------
def _num(tok, scale):
    tok = tok.strip()
    return float(tok[:-1]) * scale / 100 if tok.endswith("%") else float(tok)


def parse_color(tok):
    """-> (r, g, b, a) or None."""
    low = tok.lower()
    if low.startswith("#"):
        h = low[1:]
        if len(h) in (3, 4):
            h = "".join(ch * 2 for ch in h)
        if len(h) not in (6, 8):
            return None
        return (*hexrgb(h[:6]), int(h[6:8], 16) / 255 if len(h) == 8 else 1.0)
    if low in NAMED:
        return (*NAMED[low], 1.0)
    m = re.fullmatch(r"(rgba?|hsla?)\((.*)\)", low, re.S)
    if not m or "var(" in low or "calc(" in low or "from " in low:
        return None
    parts = [p for p in re.split(r"[,\s/]+", m.group(2).strip()) if p]
    if len(parts) not in (3, 4):
        return None
    try:
        alpha = _num(parts[3], 1) if len(parts) == 4 else 1.0
        if m.group(1).startswith("rgb"):
            return (*(round(_num(p, 255)) for p in parts[:3]), alpha)
        h = float(parts[0].rstrip("deg")) % 360
        s, l = _num(parts[1], 1), _num(parts[2], 1)
        s, l = (s / 100 if s > 1 else s), (l / 100 if l > 1 else l)
        c = (1 - abs(2 * l - 1)) * s
        x = c * (1 - abs((h / 60) % 2 - 1))
        r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][int(h // 60) % 6]
        return (*(round((v + l - c / 2) * 255) for v in (r, g, b)), alpha)
    except ValueError:
        return None


def fmt(rgb, alpha):
    if alpha >= 0.999:
        return "#%02x%02x%02x" % rgb
    return "rgba(%d,%d,%d,%s)" % (*rgb, ("%.3f" % alpha).rstrip("0").rstrip("."))


HEX_FN = re.compile(r"#[0-9a-fA-F]{3,8}(?![0-9a-zA-Z_-])|(?:rgba?|hsla?)\([^()]*\)")
NAMED_RE = re.compile(r"(?<![\w#.-])(" + "|".join(sorted(NAMED, key=len, reverse=True)) + r")(?![\w-])", re.I)
TRIPLET = re.compile(r"\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*")

stats = {}


def remap_token(m, glyph=False, bg=False):
    tok = m.group(0)
    c = parse_color(tok)
    if c is None or c[3] == 0:
        return tok
    rgb = map_rgb(c[:3], c[3], glyph, bg)
    if rgb == tuple(c[:3]):
        return tok
    out = fmt(rgb, c[3])
    stats[tok.lower()] = stats.get(tok.lower(), 0) + 1
    return out


def string_end(s, i):
    """s[i] is a quote -> index just past its closing quote."""
    j = i + 1
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == s[i]:
            return j + 1
        j += 1
    return len(s)


def split_protected(value):
    """Yield (segment, is_protected) - strings and url(...) are protected."""
    i, n, start = 0, len(value), 0
    while i < n:
        if value[i] in "'\"":
            j = string_end(value, i)
        elif value[i:i + 4].lower() == "url(":
            k = i + 4
            while k < n and value[k] in " \t\n":
                k += 1
            if k < n and value[k] in "'\"":  # quoted url: parens inside the string don't end it
                k = string_end(value, k)
            j = value.find(")", k)
            j = n if j < 0 else j + 1
        else:
            i += 1
            continue
        yield value[start:i], False
        yield value[i:j], True
        start = i = j
    yield value[start:], False


SVG_COLOR = re.compile(r"((?:fill|stroke|stop-color|flood-color|color)\s*[=:]\s*\\?['\"]?)(%23|#)"
                       r"([0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-zA-Z])", re.I)


def remap_svg(url):
    """Recolour fill/stroke/stop-color inside an inline SVG data URI (icons, patterns)."""
    if "data:image/svg" not in url[:60].lower():
        return url

    def rep(m):
        c = parse_color("#" + m.group(3))
        rgb = map_rgb(c[:3])
        return m.group(0) if rgb == tuple(c[:3]) else m.group(1) + m.group(2) + "%02x%02x%02x" % rgb
    return SVG_COLOR.sub(rep, url)


def remap_value(prop, value):
    if prop.startswith("--") and TRIPLET.fullmatch(value):
        r, g, b = (int(x) for x in TRIPLET.fullmatch(value).groups())
        return "%d, %d, %d" % map_rgb((r, g, b))
    named = bool(COLOR_PROP.match(prop))
    bg = prop.startswith("background") or (prop.startswith("--") and any(k in prop for k in ("bg", "background")))
    glyph = prop in ("fill", "stroke")
    sub = lambda m: remap_token(m, glyph, bg)  # noqa: E731
    out = []
    for seg, protected in split_protected(value):
        if not protected:
            seg = HEX_FN.sub(sub, seg)
            if named:
                seg = NAMED_RE.sub(sub, seg)
        elif seg[:4].lower() == "url(":
            seg = remap_svg(seg)
        out.append(seg)
    value = "".join(out)
    if prop in ("box-shadow", "text-shadow", "-webkit-box-shadow"):
        return drop_glows(value)
    if prop.startswith("background"):
        return flatten_gradients(value)
    if prop.startswith("--"):  # variables named like backgrounds are treated as backgrounds; masks never
        bg_var = "mask" not in prop and any(k in prop for k in ("bg", "background", "gradient"))
        return flatten_gradients(value, translucent_too=bg_var)
    return value


GRADIENT = re.compile(r"(?:repeating-)?(?:linear|radial|conic)-gradient\(", re.I)
NEUTRAL_HEXES = set(NEUTRALS)
NEUTRAL_L = {h: lab[0] for h, lab in zip(NEUTRALS, NEUTRAL_LABS)}


NONE_LAYER = "linear-gradient(transparent,transparent)"  # keeps layer counts for background-size lists
L_OVERLAY0 = NEUTRAL_L["#6c7086"]


def gradient_stops(func):
    """[(rgba, position %)] with CSS defaults filled in (first 0, last 100, evenly in between)."""
    stops = []
    for arg in split_top(func[func.index("(") + 1:-1], ","):
        toks = HEX_FN.findall(arg)
        c = parse_color(toks[0]) if toks else None
        if c:
            pos = re.search(r"(-?\d*\.?\d+)%", HEX_FN.sub(" ", arg))
            stops.append([c, float(pos.group(1)) if pos else None])
    if stops:
        stops[0][1] = 0.0 if stops[0][1] is None else stops[0][1]
        stops[-1][1] = 100.0 if stops[-1][1] is None else stops[-1][1]
        for i in range(1, len(stops)):
            if stops[i][1] is None:
                j = next(k for k in range(i, len(stops)) if stops[k][1] is not None)
                stops[i][1] = stops[i - 1][1] + (stops[j][1] - stops[i - 1][1]) / (j - i + 1)
    return stops


def dominant(stops):
    """The stop colour that covers the most of the gradient; accents win near-ties (a dark->blue
    button is a blue button)."""
    def cover(i):
        lo = 0 if i == 0 else (stops[i - 1][1] + stops[i][1]) / 2
        hi = 100 if i == len(stops) - 1 else (stops[i][1] + stops[i + 1][1]) / 2
        return hi - lo + (10 if fmt(stops[i][0][:3], 1) in ACCENT_HEXES else 0)
    return stops[max(range(len(stops)), key=cover)][0]


def is_dark(c):
    h = fmt(c[:3], 1)
    return NEUTRAL_L.get(h, to_lab(c[:3])[0]) <= NEUTRAL_L["#1e1e2e"] and h not in ACCENT_HEXES


def flat_gradient(func, translucent_too=True):
    """Flat design, not fully flat: opaque gradients -> one colour (the accent, else the grey covering
    most of it); translucent layers -> a flat tint of their strongest stop (keeps cards/panels/pills
    as layers); radial glows -> nothing; dark fades/vignettes over game art kept.
    translucent_too=False for CSS variables (may be masks)."""
    stops = gradient_stops(func)
    if not stops:
        return func
    colors = [c for c, _ in stops]
    hexes = [fmt(c[:3], 1) for c in colors]
    if all(c[3] >= 0.999 for c in colors) and "transparent" not in func.lower():
        flat = fmt(dominant(stops)[:3], 1)
        if flat not in NEUTRAL_HEXES | ACCENT_HEXES:
            return func
        return f"linear-gradient({flat},{flat})"
    if not translucent_too:
        return func
    visible = [c for c in colors if c[3] > 0]
    if all(is_dark(c) for c in visible):
        return func  # fade or vignette over game art
    if not re.match(r"(?:repeating-)?linear", func, re.I):
        return NONE_LAYER  # radial/conic glow
    neutrals = [c for c in visible if fmt(c[:3], 1) not in ACCENT_HEXES and not is_dark(c)]
    tint = max(neutrals or visible, key=lambda c: c[3])  # cards are neutral; accent edges are highlights
    tint = fmt(tint[:3], tint[3])
    return f"linear-gradient({tint},{tint})"


def drop_glows(value):
    """Flat & modern: accent-coloured shadows with real blur are glows -> transparent. Tight focus
    rings (blur <= 4px) stay, they show keyboard/controller focus."""
    parts = split_top(value, ",")
    for i, part in enumerate(parts):
        colors = [(t, parse_color(t)) for t in HEX_FN.findall(part)]
        lengths = [m for m in (re.fullmatch(r"(-?\d*\.?\d+)(px|r?em)?", t) for t in HEX_FN.sub(" ", part).split()) if m]
        blur = float(lengths[2].group(1)) * (16 if lengths[2].group(2) else 1) if len(lengths) >= 3 else 0
        if blur > 4 and any(c and fmt(c[:3], 1) in ACCENT_HEXES for _, c in colors):
            for tok, _ in colors:
                part = part.replace(tok, "transparent")
            parts[i] = part
    return ",".join(parts)


def flatten_gradients(value, translucent_too=True):
    out, i = [], 0
    for m in GRADIENT.finditer(value):
        if m.start() < i:
            continue
        depth, j = 0, m.end() - 1
        while j < len(value):
            depth += {"(": 1, ")": -1}.get(value[j], 0)
            if depth == 0:
                break
            j += 1
        out.append(value[i:m.start()] + flat_gradient(value[m.start():j + 1], translucent_too))
        i = j + 1
    return "".join(out) + value[i:]


# ---------- minimal CSS parser / emitter ----------
# Every scanner skips backslash escapes: Steam's virtual keyboard has classes like `.KeyTheme_\{`.
def find_brace(css, i):
    """Index of the next real '{' at or after i (skipping escapes and strings), or -1."""
    n = len(css)
    while i < n:
        ch = css[i]
        if ch == "\\":
            i += 2
        elif ch in "'\"":
            i = string_end(css, i)
        elif ch == "{":
            return i
        else:
            i += 1
    return -1


def match_close(css, i):
    """css[i] == '{' -> index of the matching '}'."""
    depth, n = 0, len(css)
    while i < n:
        ch = css[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "/" and css.startswith("/*", i):
            i = css.find("*/", i + 2)
            i = n if i < 0 else i + 2
            continue
        if ch in "'\"":
            i = string_end(css, i)
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def split_top(text, sep):
    parts, depth, buf, quote, esc = [], 0, [], None, False
    for ch in text:
        if esc:
            esc = False
        elif ch == "\\":
            esc = True
        elif quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    parts.append("".join(buf))
    return parts


LEGACY_PSEUDO = re.compile(r":(?=(?:before|after|first-line|first-letter)\b)")


def bump(selector):
    """None if the selector list is invalid (empty entry): browsers drop such rules, but a bare
    bump would turn it into a match-everything selector."""
    out = []
    for sel in split_top(selector, ","):
        sel = sel.strip()
        if not sel:
            return None
        depth, pos = 0, None
        for i, ch in enumerate(sel):
            if i and sel[i - 1] == "\\":
                continue
            depth += ch in "([" and 1 or (ch in ")]" and -1 or 0)
            if depth == 0 and ch == ":" and (sel.startswith("::", i) or LEGACY_PSEUDO.match(sel, i)):
                pos = i
                break
        out.append(sel + BUMP if pos is None else sel[:pos] + BUMP + sel[pos:])
    return ",".join(out)


COMMENT = re.compile(r"/\*.*?\*/", re.S)


def split_body(body):
    """Split a rule body into declaration strings and nested (prelude, body) blocks (CSS nesting)."""
    decls, nested, i, n, start, depth = [], [], 0, len(body), 0, 0
    while i < n:
        ch = body[i]
        if ch == "\\":
            i += 2
            continue
        if body.startswith("/*", i):
            j = body.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if ch in "'\"":
            i = string_end(body, i)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == ";" and depth == 0:
            decls.append(body[start:i])
            start = i + 1
        elif ch == "{" and depth == 0:
            end = match_close(body, i)
            nested.append((COMMENT.sub("", body[start:i]).strip(), body[i + 1:end]))
            i = start = end + 1
            continue
        i += 1
    decls.append(body[start:])
    return decls, nested


FAMILIES = ("background", "border", "outline", "text-decoration", "column-rule", "-webkit-text-stroke")
CHANGED_FAMILIES = set()  # filled by the first pass
MIRROR = False  # second pass: also copy unchanged declarations of families recoloured anywhere


def family(prop):
    # a bumped copy of `background:#x` resets repeat/image/position, so every rule touching a
    # recoloured family needs a copy too, or Steam's colourless rules (`background:none`,
    # `background-repeat:no-repeat`, `border-width:0`) would lose to ours
    if prop.startswith("--"):
        return prop
    if "radius" in prop or prop in ("border-collapse", "border-spacing"):
        return None
    return next((f for f in FAMILIES if prop.startswith(f)), prop)


ACCENT_FILL_TOKENS = set()  # first pass: subject compounds (classes + pseudos) that get opaque accent fills


def subject_tokens(selector):
    """(ancestor context, class/pseudo tokens of the last compound):
    '.a .b.c:hover' -> ('.a', {'.b', '.c', ':hover'})."""
    sel = selector.strip()
    last = re.split(r"\s*[\s>+~]\s*(?![^(]*\))", sel)[-1]
    context = " ".join(sel[:len(sel) - len(last)].split())
    return context, frozenset(re.findall(r"\.(?:\\.|[\w-])+|::?[\w-]+(?:\([^)]*\))?", last))


def is_fill_variant(selector):
    """The rule targets an element (or a state of it) that another rule gives an accent fill."""
    sels = [subject_tokens(s) for s in split_top(selector, ",")]
    return any(fctx == ctx and fill <= toks for ctx, toks in sels for fctx, fill in ACCENT_FILL_TOKENS
               if any(t.startswith(".") for t in fill))


def is_light(value):
    return any(NEUTRAL_L.get(h, 0) >= L_OVERLAY0 for h in re.findall(r"#[0-9a-f]{6}", value))


def remap_decls(body, keep_all=False, selector=""):
    decl_list, nested = split_body(body)
    decls, changed = [], False
    for d in decl_list:
        d = COMMENT.sub("", d) if "/*" in d else d
        if ":" not in d:
            continue
        prop, value = d.split(":", 1)
        prop = prop.strip()
        if not prop:
            continue
        new = remap_value(prop.lower(), value)
        if new != value:
            changed = True
            CHANGED_FAMILIES.add(family(prop.lower()))
            decls.append(prop + ":" + new.strip())
        elif keep_all or (MIRROR and family(prop.lower()) in CHANGED_FAMILIES):
            decls.append(prop + ":" + value.strip())
    pairs = [d.split(":", 1) for d in decls]
    bgs = [v for p, v in pairs if p.strip().lower().startswith("background")]
    fill = any(h in v for v in bgs for h in ACCENT_HEXES)
    variant = bool(selector) and MIRROR and not fill and is_fill_variant(selector)
    blocks = []
    if not keep_all and (fill or variant):
        # Catppuccin: crust text on accent fills (buttons, badges). Steam often colours that text from a
        # more specific descendant rule (`.title a:link`), so it goes one bump higher via a nested
        # `&:not(#\#)`; fill variants (`.btn.Primary.Disabled`) get the same weight so they still win.
        idx = next((i for i, (p, _) in enumerate(pairs) if p.strip().lower() == "color"), None)
        value = None
        if fill:
            value = ON_ACCENT
            if selector:
                ACCENT_FILL_TOKENS.update(subject_tokens(s) for s in split_top(selector, ","))
        elif idx is not None:
            own_bg = any(re.search(r"#[0-9a-f]{6}", v) for v in bgs)
            value = ON_ACCENT if is_light(pairs[idx][1]) and not own_bg else pairs[idx][1].replace("!important", "").strip()
        if value:
            entry = "color:" + value + (" !important" if idx is not None and "!important" in pairs[idx][1] else "")
            if idx is not None:
                del decls[idx]
            if "::" in selector or LEGACY_PSEUDO.search(selector):  # '&' can't match pseudo-elements
                decls.append(entry)
            else:
                blocks.append("&" + BUMP + "{" + entry + "}")
            changed = True
            CHANGED_FAMILIES.add("color")
    for prelude, inner in nested:  # nested rules inherit the parent's bump through '&'
        text, inner_changed = remap_decls(inner, keep_all)
        if text:
            changed |= inner_changed
            blocks.append(prelude + "{" + text + "}")
    return ";".join(decls) + (";" if decls and blocks else "") + "".join(blocks), changed


def process(css):
    out, i, n = [], 0, len(css)
    while i < n:
        if css.startswith("/*", i):
            j = css.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        brace, semi = find_brace(css, i), css.find(";", i)
        if brace < 0:
            break
        if 0 <= semi < brace and css[i:semi].lstrip().startswith("@"):  # @import/@charset
            i = semi + 1
            continue
        prelude = COMMENT.sub("", css[i:brace]).strip()
        end = match_close(css, brace)
        body = css[brace + 1:end]
        i = end + 1
        low = prelude.lower()
        if low.startswith(("@media", "@supports", "@container", "@layer", "@document")):
            inner = process(body)
            if inner:
                out.append(prelude + "{" + inner + "}")
        elif re.match(r"@(-webkit-)?keyframes", low):
            frames, any_changed = [], False
            for sub in re.finditer(r"([^{}]+)\{([^{}]*)\}", body):
                decls, changed = remap_decls(sub.group(2), keep_all=True)
                any_changed |= changed
                frames.append(sub.group(1).strip() + "{" + decls + "}")
            if any_changed:
                out.append(prelude + "{" + "".join(frames) + "}")
        elif low.startswith("@"):
            continue  # @font-face, @page, @property ...
        else:
            decls, _ = remap_decls(body, selector=prelude)
            selector = bump(prelude) if decls else None
            if selector:
                out.append(selector + "{" + decls + "}")
    return "".join(out)


def self_check():
    assert parse_color("#fff") == (255, 255, 255, 1.0)
    assert parse_color("rgba(0, 0, 0, .5)") == (0, 0, 0, 0.5)
    assert parse_color("hsla(0,0%,100%,.06)")[:3] == (255, 255, 255)
    assert parse_color("rgba(var(--x),.5)") is None
    assert fmt(map_rgb((255, 255, 255)), 1) == "#cdd6f4", "white -> Mocha text"
    assert remap_value("box-shadow", "0 0 4px rgba(0,0,0,.5)") == "0 0 4px rgba(0,0,0,.5)", "black untouched"
    assert fmt(map_rgb(hexrgb("#11111b")), 1) == "#11111b", "crust is a fixed point"
    assert fmt(map_rgb(hexrgb("#1a9fff")), 1) == ACCENT == "#cba6f7", "Steam blue -> Mocha mauve"
    assert fmt(map_rgb(hexrgb("#000000")), 1) == "#11111b", "opaque black -> crust"
    assert remap_value("fill", "#c1ffcb") == ON_ACCENT and remap_value("fill", "#fff") == "#cdd6f4", "play glyph"
    assert remap_value("color", "#67c1f5") == ACCENT, "Steam link blue -> accent"
    assert remap_value("background", "linear-gradient(to right, #09141B 0%, #319DDD 100%)") == \
        "linear-gradient(#cba6f7,#cba6f7)", "dark->blue button is an accent button"
    assert remap_value("background", "#417a9b") in NEUTRALS, "muted store panel blue -> surface"
    assert remap_value("color", "#4c91ac") == ACCENT, "muted online-status blue text -> accent"
    assert remap_value("--x-bg", "radial-gradient(ellipse at 0 0, rgb(43,82,128) 0%, rgb(25,51,87) 60%, "
                       "rgb(33,63,98) 100%)") in {f"linear-gradient({h},{h})" for h in NEUTRALS}, "muted card bg"
    assert remap_value("background-image", "linear-gradient(rgb(61, 68, 80) 0%, #23262e 20%), url(x.png)") == \
        "linear-gradient(#1e1e2e,#1e1e2e), url(x.png)", "flat surfaces"
    fade = "linear-gradient(rgba(0,0,0,0) 0%, #23262e 100%)"
    assert remap_value("background", fade) == fade.replace("#23262e", "#1e1e2e"), "fades over art kept"
    assert remap_value("background", "radial-gradient(circle, rgba(94,174,255,.35) 0%, rgba(94,174,255,0) 70%), #1b2838") \
        == NONE_LAYER + ", " + fmt(map_rgb(hexrgb("#1b2838")), 1), "glow removed, colour kept"
    assert remap_value("background-image", "linear-gradient(rgba(255,255,255,.1), transparent)") == \
        "linear-gradient(rgba(205,214,244,0.1),rgba(205,214,244,0.1))", "sheen -> flat highlight"
    assert remap_value("background", "linear-gradient(to top, #171a21 0%, #3d4450 80%)") == \
        "linear-gradient(#313244,#313244)", "dominant colour, not darkest"
    assert remap_value("background", "linear-gradient(-60deg, rgba(103,112,123,.3) 0%, rgba(220,222,223,.3) 100%)") == \
        "linear-gradient(rgba(88,91,112,0.3),rgba(88,91,112,0.3))", "translucent pill keeps its layer"
    assert remap_value("background", "linear-gradient(#59bf40, #3d4450)") == "linear-gradient(#a6e3a1,#a6e3a1)"
    assert remap_value("box-shadow", "0 6px 24px 4px rgba(26,159,255,.35)") == "0 6px 24px 4px transparent", "glow"
    assert remap_value("box-shadow", "0 0 0 2px #1a9fff, 0 4px 8px rgba(0,0,0,.5)") == \
        "0 0 0 2px #cba6f7, 0 4px 8px rgba(0,0,0,.5)", "focus ring + neutral shadow kept"
    assert remap_value("background", "linear-gradient(to right, rgba(69,71,90,.3) 40%, rgba(69,71,90,.05))") == \
        "linear-gradient(rgba(69,71,90,0.3),rgba(69,71,90,0.3))", "one-colour fade -> flat tint"
    mask = "radial-gradient(#000 50%, rgba(0,0,0,0) 100%)"
    for prop in ("--m", "-webkit-mask-image"):
        assert remap_value(prop, mask) == mask.replace("#000", "#11111b"), "masks keep their shape: " + prop
    assert remap_value("--g", "linear-gradient(55deg, #3d4450, #3d4450)") == "linear-gradient(#313244,#313244)"
    assert remap_value("--multi-color-bg-gradient-2", "linear-gradient(0deg, rgba(61,68,80,.45) 5%, rgba(26,159,255,.55))") \
        == "linear-gradient(rgba(49,50,68,0.45),rgba(49,50,68,0.45))", "panel keeps a surface tint, accent edge dropped"
    assert remap_value("--x-bg", "linear-gradient(315deg, rgba(26,159,255,.9), rgba(102,192,244,.9))") == \
        "linear-gradient(rgba(203,166,247,0.9),rgba(203,166,247,0.9))", "translucent accent fill kept, flat"
    for steam in ("#3d4450", "#8b929a", "#23262e", "#59bf40", "#ffc82c", "#d13447", "#67c1f5"):
        assert fmt(map_rgb(hexrgb(steam)), 1) in set(NEUTRALS) | ACCENT_HEXES, "palette only: " + steam
    assert bump(".a .b::before,.c:hover") == ".a .b:not(#\\#)::before,.c:hover:not(#\\#)"
    assert bump("::-webkit-scrollbar") == ":not(#\\#)::-webkit-scrollbar"
    assert bump(".x:not(.y,.z)") == ".x:not(.y,.z):not(#\\#)"
    assert bump(".a, ") is None and bump("") is None, "invalid list must not become match-everything"
    assert process(".a,{color:#fff}") == ""
    assert process(".k\\{{color:#fff}.k\\'{color:#fff}.z{color:#fff}") == \
        ".k\\{:not(#\\#){color:#cdd6f4}.k\\':not(#\\#){color:#cdd6f4}.z:not(#\\#){color:#cdd6f4}", "escaped { and ' in classes"
    assert remap_value("background", "url(a.png) #fff") == "url(a.png) #cdd6f4"
    svg = "url(\"data:image/svg+xml,<svg><g transform='rotate(-10)' fill='%23ffffff'/><rect fill='url(%23abc)'/></svg>\")"
    assert remap_value("background", svg + ", linear-gradient(#000, rgba(0,0,0,.5))") == \
        svg.replace("%23ffffff", "%23cdd6f4") + ", linear-gradient(#11111b, rgba(0,0,0,.5))", "quoted url with parens + svg"
    assert remap_value("--rgb", "255, 255, 255") == "205, 214, 244"
    assert process(".a{color:#fff;width:1px}@media(x){.b{background:#fff}.c{box-shadow:0 0 1px rgba(0,0,0,.5)}}") == \
        ".a:not(#\\#){color:#cdd6f4}@media(x){.b:not(#\\#){background:#cdd6f4}}"
    assert process("/*c,d*/.a{color:#fff;&:hover {\n color: white}}.b{color:#fff}") == \
        ".a:not(#\\#){color:#cdd6f4;&:hover{color:#cdd6f4}}.b:not(#\\#){color:#cdd6f4}", "CSS nesting"
    assert process(".p{background:#1a9fff;color:#fff !important}") == \
        ".p:not(#\\#){background:#cba6f7;&:not(#\\#){color:#11111b !important}}", "crust text on accent fill"
    assert process(".q{background:linear-gradient(#47bfff,#1a44c2)}") == \
        ".q:not(#\\#){background:linear-gradient(#cba6f7,#cba6f7);&:not(#\\#){color:#11111b}}"
    assert process(".r::before{background:#1a9fff}") == ".r:not(#\\#)::before{background:#cba6f7;color:#11111b}"
    assert process(".a{width:1px;&:hover{color:#fff}}") == ".a:not(#\\#){&:hover{color:#cdd6f4}}"
    assert process(strip_comments("/* .x { color: red } */.b{color:#fff}/* open")) == ".b:not(#\\#){color:#cdd6f4}"
    global MIRROR
    CHANGED_FAMILIES.clear()
    src = ".i{background:#3d4450;border-radius:2px}.i.s{background-repeat:no-repeat;color:inherit}.f{border-width:0}"
    process(src)
    MIRROR = True
    assert process(src) == (".i:not(#\\#){background:" + fmt(map_rgb(hexrgb("#3d4450")), 1) + "}"
                            ".i.s:not(#\\#){background-repeat:no-repeat}"), "mirror colourless rules of recoloured families"
    MIRROR = False
    CHANGED_FAMILIES.clear()
    ACCENT_FILL_TOKENS.clear()
    src = (".g{background:#1a9fff}.g.d{color:#fff}.g.off{background:#3d4450;color:#fff}"
           ".b:hover{background:#1a9fff}.b{color:#fff}.x .g a{color:#fff}"
           ".c1 .dd:focus{background:#1a9fff}.c2 .dd:focus{color:#fff}")
    process(src)
    MIRROR = True
    out = process(src)
    assert ".g.d:not(#\\#){&:not(#\\#){color:#11111b}}" in out, "text of an accent fill set by another rule"
    assert ".g.off:not(#\\#){background:#313244;&:not(#\\#){color:#cdd6f4}}" in out, "variant with own surface keeps light text"
    assert ".b:not(#\\#){color:#cdd6f4}" in out, "hover-only fill must not darken normal text"
    assert ".x .g a:not(#\\#){color:#cdd6f4}" in out, "descendants untouched"
    assert ".c2 .dd:focus:not(#\\#){color:#cdd6f4}" in out, "fill in another context must not leak"
    MIRROR = False
    CHANGED_FAMILIES.clear()
    ACCENT_FILL_TOKENS.clear()


def strip_comments(css):
    # comments may contain braces ("/* .x { color: red } */"); unterminated ones run to EOF
    return re.sub(r"/\*.*?(?:\*/|$)", "", css, flags=re.S)


def build(paths, out_name, header):
    global MIRROR
    sources = [(Path(p).name, strip_comments(Path(p).read_text(encoding="utf-8", errors="replace"))) for p in paths]
    CHANGED_FAMILIES.clear()
    ACCENT_FILL_TOKENS.clear()
    MIRROR = False
    for _, css in sources:  # pass 1: which families get recoloured, which elements get accent fills
        process(css)
    stats.clear()
    MIRROR = True
    chunks = [header]
    for name, css in sources:
        chunks.append(f"/* from {name} */\n" + process(css) + "\n")
    MIRROR = False
    out = HERE / out_name
    out.write_text("".join(chunks), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KiB, {sum(stats.values())} colours remapped)")


def main():
    self_check()
    mode, args = (sys.argv[1] if len(sys.argv) > 1 else "client"), sys.argv[2:]
    header = "/* GENERATED by generate.py - do not edit, re-run after Steam updates */\n"
    if mode == "client":
        files = sorted(p for p in STEAMUI_CSS.glob("*.css") if not p.name.endswith(".original.css"))
        if not files:  # an empty client.css would replace the one Khione comes with
            sys.exit("Steam hasn't been opened yet. Open it once first.")
        build(files, "client.css", header)
    elif mode == "web":
        # shortcut: store chunk~*.css names change on Valve deploys; stale ones 404 and are skipped
        for site in ("store", "community"):
            with tempfile.TemporaryDirectory() as tmp:
                paths = []
                for i, url in enumerate((HERE / f"{site}-urls.txt").read_text().split()):
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    try:
                        data = urllib.request.urlopen(req, timeout=20).read()
                    except OSError as e:
                        print("skip", url, e)
                        continue
                    if data[:2] == b"\x1f\x8b":
                        data = gzip.decompress(data)
                    paths.append(Path(tmp) / f"{i:03d}-{url.rsplit('/', 1)[-1]}")
                    paths[-1].write_bytes(data)
                build(paths, f"{site}.css", header)
    elif mode == "analyze":
        for p in args:
            process(strip_comments(Path(p).read_text(encoding="utf-8", errors="replace")))
        for tok, count in sorted(stats.items(), key=lambda kv: -kv[1])[:int(len(stats) and 60)]:
            c = parse_color(tok)
            print(f"{count:6d}  {tok:28s} -> {fmt(map_rgb(c[:3]), c[3])}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
