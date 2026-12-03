#!/usr/bin/env python3
"""Сирі кадри RGB565 (320x240, little-endian) -> PNG; з --sheet збирає контактний аркуш."""
import struct
import sys
from PIL import Image

W, H = 320, 240

def load(path):
    d = open(path, "rb").read()
    img = Image.new("RGB", (W, H))
    px = img.load()
    for i in range(W * H):
        v = struct.unpack_from("<H", d, i * 2)[0]
        px[i % W, i // W] = (((v >> 11) & 31) * 255 // 31, ((v >> 5) & 63) * 255 // 63, (v & 31) * 255 // 31)
    return img

if __name__ == "__main__":
    out = sys.argv[1]
    paths = sys.argv[2:]
    scale = 2
    cols = 2
    rows = (len(paths) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (W * scale + 8), rows * (H * scale + 8)), (60, 60, 60))
    for n, p in enumerate(paths):
        im = load(p).resize((W * scale, H * scale), Image.NEAREST)
        sheet.paste(im, ((n % cols) * (W * scale + 8) + 4, (n // cols) * (H * scale + 8) + 4))
    sheet.save(out)
