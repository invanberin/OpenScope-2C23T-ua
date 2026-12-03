#pragma once

#include <stdint.h>

const uint8_t *font5x7_get(char c);

// UTF-8 -> кодова точка (1-2 байти) і гліф за кодовою точкою (латиниця + українська кирилиця).
uint16_t font_utf8_next(const char **s);
const uint8_t *font_glyph(uint16_t cp);
