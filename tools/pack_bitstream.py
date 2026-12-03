#!/usr/bin/env python3
"""Пакує масив fpga_bitstream з C-файлу: серії нулів -> 0x00,<кількість 1..255>.

Використання: pack_bitstream.py <вхід.c> <вихід.c>
Вхід може бути як звичайним (сирим), так і вже запакованим файлом із тим самим
маркером; перед пакуванням перевіряється, що розпаковка дає ті самі байти.
"""
import re
import sys


def parse_c(path):
    text = open(path).read()
    body = text[text.index("{"):text.index("};")]
    data = bytes(int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{2})", body))
    m = re.search(r"fpga_bitstream_len\s*=\s*(\d+)", text)
    return data, int(m.group(1)), "PACKED" in text


def pack(raw):
    out = bytearray()
    i = 0
    while i < len(raw):
        if raw[i] == 0:
            j = i
            while j < len(raw) and raw[j] == 0 and j - i < 255:
                j += 1
            out += bytes((0, j - i))
            i = j
        else:
            out.append(raw[i])
            i += 1
    return bytes(out)


def unpack(packed, length):
    out = bytearray()
    i = 0
    while len(out) < length:
        b = packed[i]
        i += 1
        if b:
            out.append(b)
        else:
            out += bytes(packed[i])
            i += 1
    return bytes(out)


def main():
    src, dst = sys.argv[1], sys.argv[2]
    data, length, is_packed = parse_c(src)
    raw = unpack(data, length) if is_packed else data
    assert len(raw) == length, (len(raw), length)
    packed = pack(raw)
    assert unpack(packed, length) == raw
    lines = ['#include "fpga_bitstream.h"', "",
             "// PACKED: серії нулів замінено парою 0x00,<кількість>. Розпаковка: fpga_bs_next().",
             "// Створено tools/pack_bitstream.py; fpga_bitstream_len — довжина РОЗПАКОВАНИХ даних.",
             "const uint8_t fpga_bitstream[] = {"]
    for k in range(0, len(packed), 12):
        lines.append("    " + ", ".join("0x%02X" % v for v in packed[k:k + 12]) + ",")
    lines += ["};", "", "const unsigned int fpga_bitstream_len = %d;" % length, ""]
    open(dst, "w").write("\n".join(lines))
    print("raw", length, "packed", len(packed))


main()
