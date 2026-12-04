#!/usr/bin/env python3
"""Add the Ukrainian letters to the text fonts in src/ui_fonts.c (fork).

tools/gen_fonts.py renders every glyph from Inter's TTF files, which are not
kept in the repository. Rendering the whole file again from another Inter
release would change every Latin glyph, so this script leaves the existing
glyphs byte for byte and only adds the Cyrillic ones, merged in code point
order (gfx.c looks glyphs up by binary search).

The Cyrillic glyphs are rendered 8x oversampled and box-filtered down. That is
unhinted rendering, as from the TTF files, and it matches the existing Latin
glyphs more closely than FreeType's hinted output at the target size does.
The phase row below was picked by comparing Latin letters rendered this way
with the ones in the file.

Usage:
    python3 tools/add_cyrillic.py /path/to/Inter-SemiBold.(ttf|otf) src/ui_fonts.c > new_ui_fonts.c

Running it on a file that already carries the letters replaces them.
"""

import re
import sys

from PIL import ImageFont

UKRAINIAN = ("АБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЬЮЯ"
             "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя" "’")
CYRILLIC_LO, CYRILLIC_HI = 0x0400, 0x04FF

OVERSAMPLE = 8
# name, pixel size, vertical phase in 1/OVERSAMPLE pixel
TARGETS = [("font_large", 26, 2), ("font_medium", 13, 0), ("font_small", 10, 0)]

FONT_RE = re.compile(
    r"static const uint8_t (\w+)_data\[\d+\] = \{\n(.*?)\};\n\n"
    r"static const lcd_glyph_t \1_glyphs\[\d+\] = \{\n(.*?)\};\n\n"
    r"const lcd_font_t \1 = \{\1_glyphs, \1_data, \d+, (\d+), (\d+)\};\n",
    re.S)
GLYPH_RE = re.compile(r"\{0x([0-9A-F]+), (\d+), (\d+), (-?\d+), (-?\d+), (\d+), (\d+)\}")


def rle(alpha):
    out = bytearray()
    i = 0
    while i < len(alpha):
        a = alpha[i]
        limit = 64 if a in (0, 15) else 4
        n = 1
        while i + n < len(alpha) and alpha[i + n] == a and n < limit:
            n += 1
        if a == 0:
            out.append(n - 1)
        elif a == 15:
            out.append(0x40 | (n - 1))
        else:
            out.append(0x80 | (a << 2) | (n - 1))
        i += n
    return out


def glyph_bytes(data, glyphs, index):
    """The RLE bytes of one glyph: up to the next glyph's offset."""
    if not glyphs[index][1]:
        return b""
    off = glyphs[index][6]
    later = [g[6] for g in glyphs if g[6] > off]
    return bytes(data[off:min(later) if later else len(data)])


def render(path, size, phase, ch):
    big = ImageFont.truetype(path, size * OVERSAMPLE)
    mask, (ox, oy) = big.getmask2(ch, mode="L")
    w, h = mask.size
    oy += phase
    x_first, y_first = ox // OVERSAMPLE - 1, oy // OVERSAMPLE - 1
    cols = (ox + w) // OVERSAMPLE + 1 - x_first
    rows = (oy + h) // OVERSAMPLE + 1 - y_first
    acc = [0] * (cols * rows)
    for y in range(h):
        for x in range(w):
            v = mask.getpixel((x, y))
            if v:
                acc[((oy + y) // OVERSAMPLE - y_first) * cols + (ox + x) // OVERSAMPLE - x_first] += v
    a = [min(255, round(v / (OVERSAMPLE * OVERSAMPLE))) for v in acc]
    a4 = [(v + 8) // 17 for v in a]
    used_rows = [y for y in range(rows) if any(a4[y * cols + x] for x in range(cols))]
    used_cols = [x for x in range(cols) if any(a4[y * cols + x] for y in range(rows))]
    adv = round(ImageFont.truetype(path, size).getlength(ch))
    if not used_rows:
        return (ord(ch), 0, 0, 0, 0, adv), b""
    y0, y1, x0, x1 = used_rows[0], used_rows[-1], used_cols[0], used_cols[-1]
    bitmap = [a4[y * cols + x] for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    return (ord(ch), x1 - x0 + 1, y1 - y0 + 1, x_first + x0, y_first + y0, adv), bytes(rle(bitmap))


def emit(name, entries, line_height, ascent):
    data = bytearray()
    rows = []
    for (cp, w, h, xo, yo, adv), blob in entries:
        rows.append((cp, w, h, xo, yo, adv, len(data)))
        data += blob
    assert len(data) < 65536
    out = [f"static const uint8_t {name}_data[{len(data)}] = {{\n"]
    for i in range(0, len(data), 20):
        out.append("    " + ", ".join(f"0x{b:02X}" for b in data[i:i + 20]) + ",\n")
    out.append("};\n\n")
    out.append(f"static const lcd_glyph_t {name}_glyphs[{len(rows)}] = {{\n")
    for cp, w, h, xo, yo, adv, off in rows:
        out.append(f"    {{0x{cp:04X}, {w}, {h}, {xo}, {yo}, {adv}, {off}}},\n")
    out.append("};\n\n")
    out.append(f"const lcd_font_t {name} = {{{name}_glyphs, {name}_data, {len(rows)}, "
               f"{line_height}, {ascent}}};\n")
    sys.stderr.write(f"{name}: {len(rows)} glyphs, {len(data) + len(rows) * 10} bytes\n")
    return "".join(out)


def main():
    ttf, c_file = sys.argv[1], sys.argv[2]
    text = open(c_file, encoding="utf-8").read()
    targets = {name: (size, phase) for name, size, phase in TARGETS}
    if len(sys.argv) > 3 and sys.argv[3] == "--roundtrip":
        targets = {}  # self-test: must reproduce the input byte for byte

    def rebuild(m):
        name, data_text, glyph_text, line_height, ascent = m.groups()
        data = bytes(int(v, 16) for v in re.findall(r"0x([0-9A-F]{2})", data_text))
        glyphs = [tuple(int(g[0], 16) if i == 0 else int(g[i]) for i in range(7))
                  for g in GLYPH_RE.findall(glyph_text)]
        entries = []
        for i, g in enumerate(glyphs):
            if name in targets and (CYRILLIC_LO <= g[0] <= CYRILLIC_HI or g[0] == 0x2019):
                continue  # replaced below
            entries.append((g[:6], glyph_bytes(data, glyphs, i)))
        if name in targets:
            size, phase = targets[name]
            entries += [render(ttf, size, phase, ch) for ch in UKRAINIAN]
            entries.sort(key=lambda e: e[0][0])
        return emit(name, entries, line_height, ascent)

    new_text, count = FONT_RE.subn(rebuild, text)
    assert count == 5, count
    sys.stdout.write(new_text)


if __name__ == "__main__":
    main()
