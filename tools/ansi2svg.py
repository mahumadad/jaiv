#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""ANSI terminal text → SVG, standard library only.

  python3 tools/ansi2svg.py [--cols N] < capture.ansi > capture.svg

Understands SGR bold, dim, inverse and 16/256 colors; other escape sequences are dropped.
"""
import re, sys, unicodedata
from xml.sax.saxutils import escape

CELL_W, CELL_H, PAD, BAR = 8.4, 18, 12, 28
BG, FG = "#0d1117", "#c9d1d9"
BASE16 = ("#484f58", "#ff7b72", "#3fb950", "#d29922", "#58a6ff", "#bc8cff", "#39c5cf", "#b1bac4",
          "#8b949e", "#ffa198", "#56d364", "#e3b341", "#79c0ff", "#d2a8ff", "#56d4dd", "#ffffff")
VECTOR = frozenset("─│├┤┬┴┌┐└┘┼━┄┆╭╮╰╯▁▂▃▄▅▆▇█░▒")
ESCAPES = re.compile(r"\x1b(?:\[([0-9;?]*)([A-Za-z])|\][^\x07]*\x07|.)")


def color256(n):
    if n < 16:
        return BASE16[n]
    if n < 232:
        n -= 16
        levels = (0, 95, 135, 175, 215, 255)
        return "#%02x%02x%02x" % (levels[n // 36], levels[n // 6 % 6], levels[n % 6])
    g = 8 + (n - 232) * 10
    return "#%02x%02x%02x" % (g, g, g)


def apply(style, params):
    """style is (fg, bg, bold, dim, inverse); returns it after one SGR sequence."""
    fg, bg, bold, dim, inverse = style
    codes = [int(p or 0) for p in params.split(";")]
    while codes:
        n = codes.pop(0)
        if n == 0:
            fg, bg, bold, dim, inverse = None, None, False, False, False
        elif n == 1:
            bold = True
        elif n == 2:
            dim = True
        elif n == 7:
            inverse = True
        elif n == 22:
            bold = dim = False
        elif n == 27:
            inverse = False
        elif 30 <= n <= 37:
            fg = BASE16[n - 30]
        elif 90 <= n <= 97:
            fg = BASE16[n - 82]
        elif 40 <= n <= 47:
            bg = BASE16[n - 40]
        elif 100 <= n <= 107:
            bg = BASE16[n - 92]
        elif n == 39:
            fg = None
        elif n == 49:
            bg = None
        elif n in (38, 48) and codes[:1] == [5] and len(codes) > 1:
            value, codes = color256(codes[1]), codes[2:]
            fg, bg = (value, bg) if n == 38 else (fg, value)
    return fg, bg, bold, dim, inverse


def parse(text, cols):
    """→ one list of (column, char, style) per line."""
    lines, style = [], (None, None, False, False, False)
    for raw in text.split("\n"):
        cells, col, pos = [], 0, 0
        for m in [*ESCAPES.finditer(raw), None]:
            for ch in raw[pos:m.start() if m else len(raw)]:
                if ch < " " or unicodedata.combining(ch):
                    continue
                width = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
                if col + width <= cols:
                    cells.append((col, ch, style))
                col += width
            if m:
                pos = m.end()
                if m[2] == "m":
                    style = apply(style, m[1])
        lines.append(cells)
    return lines


def runs(cells):
    """Groups neighbouring cells of the same style. Box and block characters stay on their own: they
    are drawn as vectors (see shape)."""
    out = []
    for col, ch, style in cells:
        alone = ch in VECTOR
        last = out[-1] if out else None
        if last and not alone and not last[3] and last[2] == style and last[0] + len(last[1]) == col:
            last[1] += ch
        else:
            out.append([col, ch, style, alone])
    return out


def shape(ch, x, y, color, bold):
    """Box drawing and block characters as vectors, so borders join whatever font the viewer has."""
    w, h = CELL_W, CELL_H
    cx, cy = x + w / 2, y + h / 2
    sides = {"─": "lr", "│": "ud", "├": "udr", "┤": "udl", "┬": "lrd", "┴": "lru", "┌": "rd", "┐": "ld",
             "└": "ur", "┘": "ul", "┼": "udlr", "━": "lr", "┄": "lr", "┆": "ud"}
    stroke = f'stroke="{color}" fill="none" stroke-width="{2.4 if ch == "━" else 1.6 if bold else 1.1}"'
    if ch in "┄┆":
        stroke += ' stroke-dasharray="2 2"'
    if ch in sides:
        ends = {"l": (x, cy), "r": (x + w, cy), "u": (cx, y), "d": (cx, y + h)}
        d = "".join(f"M{cx:.1f} {cy:.1f}L{ends[s][0]:.1f} {ends[s][1]:.1f}" for s in sides[ch])
        return f'<path d="{d}" {stroke}/>'
    corners = {"╭": (cx, y + h, x + w, cy), "╮": (cx, y + h, x, cy), "╰": (cx, y, x + w, cy), "╯": (cx, y, x, cy)}
    if ch in corners:
        vx, vy, hx, hy = corners[ch]
        return f'<path d="M{vx:.1f} {vy:.1f}Q{cx:.1f} {cy:.1f} {hx:.1f} {hy:.1f}" {stroke}/>'
    if ch in "▁▂▃▄▅▆▇█":
        tall = h * ("▁▂▃▄▅▆▇█".index(ch) + 1) / 8
        return f'<rect x="{x:.1f}" y="{y + h - tall:.1f}" width="{w}" height="{tall:.1f}" fill="{color}"/>'
    if ch in "░▒":
        return (f'<rect x="{x:.1f}" y="{y + 3:.1f}" width="{w}" height="{h - 6}" fill="{color}" '
                f'opacity="{0.25 if ch == "░" else 0.55}"/>')
    return None


def scene(text, cols, rows, title):
    """→ (width, height, svg elements) of one terminal screen, with the window bar when there is a title."""
    lines = parse(text.rstrip("\n"), cols)
    if rows is None:
        rows = len(lines)
    lines = lines[:rows] + [[]] * (rows - len(lines))
    top = PAD + (BAR if title else 0)
    width, height = round(cols * CELL_W + 2 * PAD), rows * CELL_H + top + PAD
    body = []
    for r, cells in enumerate(lines):
        y = top + r * CELL_H
        for col, chunk, (fg, bg, bold, dim, inverse), alone in runs(cells):
            x = PAD + col * CELL_W
            wide = 2 if unicodedata.east_asian_width(chunk[0]) in "WF" else 1
            span = len(chunk) * CELL_W * wide
            color, back = fg or FG, bg
            if inverse:
                color, back = back or BG, fg or FG
            if back:
                body.append(f'<rect x="{x:.1f}" y="{y}" width="{span:.1f}" height="{CELL_H}" fill="{back}"/>')
            if not chunk.strip():
                continue
            drawn = shape(chunk, x, y, color, bold) if alone else None
            if drawn:
                body.append(drawn)
                continue
            letters = [(x + k * CELL_W * wide, ch) for k, ch in enumerate(chunk) if ch != " "]
            attrs = f'x="{" ".join(f"{lx:.1f}" for lx, _ in letters)}" y="{y + CELL_H - 5}" fill="{color}"'
            attrs += ' font-weight="bold"' if bold else ""
            attrs += ' opacity="0.65"' if dim else ""
            body.append(f"<text {attrs}>{escape(''.join(ch for _, ch in letters))}</text>")
    head = []
    if title:
        head = [f'<circle cx="{PAD + 6 + 18 * i}" cy="16" r="5.5" fill="{c}"/>'
                for i, c in enumerate(("#ff5f57", "#febc2e", "#28c840"))]
        head.append(f'<text x="{width / 2:.0f}" y="20" fill="#8b949e" text-anchor="middle">{escape(title)}</text>')
    return width, height, [*head, *body]


def svg_open(width, height, label, desc):
    """The <svg> tag plus <title> and <desc> (what a screen reader says about the image), when there is a label."""
    tag = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
           'font-family="Menlo, \'DejaVu Sans Mono\', Consolas, \'Liberation Mono\', monospace" font-size="14"')
    if not label:
        return [tag + ">"]
    tag += ' role="img" aria-labelledby="svg-title" aria-describedby="svg-desc">'
    return [tag, f'<title id="svg-title">{escape(label)}</title>', f'<desc id="svg-desc">{escape(desc)}</desc>']


def to_svg(text, cols=160, rows=None, title="", label="", desc=""):
    """title is the text on the window bar; label and desc are the accessible <title> and <desc>."""
    width, height, body = scene(text, cols, rows, title)
    return "\n".join([*svg_open(width, height, label, desc),
                      f'<rect width="{width}" height="{height}" rx="8" fill="{BG}"/>', *body, "</svg>", ""])


def to_animated_svg(frames, cols=160, rows=None, label="", desc="", seconds=3.0):
    """frames: [(terminal text, window title)]. A CSS loop shows one after another, `seconds` each; with
    prefers-reduced-motion it stays on the first."""
    scenes = [scene(text, cols, rows, title) for text, title in frames]
    width, height = scenes[0][:2]
    n, total = len(scenes), seconds * len(scenes)
    css = [".f{opacity:0}"]
    for i in range(n):
        a, b = i / n * 100, (i + 1) / n * 100
        stops = [(0, 0)] if i else [(0, 1)]
        if i:
            stops += [(a - 0.01, 0), (a, 1)]
        stops += [(b - 0.01, 1), (b, 0)] if i < n - 1 else [(100, 1)]
        if i < n - 1:
            stops.append((100, 0))
        steps = " ".join(f"{pct:.2f}%{{opacity:{o}}}" for pct, o in stops)
        css.append(f"@keyframes f{i} {{ {steps} }}")
        css.append(f".f{i} {{ animation: f{i} {total:g}s linear infinite }}")
    css.append("@media (prefers-reduced-motion: reduce) { .f { animation: none } .f0 { opacity: 1 } }")
    groups = [f'<g class="f f{i}">\n' + "\n".join(body) + "\n</g>" for i, (_, _, body) in enumerate(scenes)]
    return "\n".join([*svg_open(width, height, label, desc), "<style>", *css, "</style>",
                      f'<rect width="{width}" height="{height}" rx="8" fill="{BG}"/>', *groups, "</svg>", ""])


if __name__ == "__main__":
    args = sys.argv[1:]
    cols = int(args[args.index("--cols") + 1]) if "--cols" in args else 160
    sys.stdout.write(to_svg(sys.stdin.read(), cols))
