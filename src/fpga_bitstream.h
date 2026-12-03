#pragma once

#include <stdint.h>

// Файл конфігурації ПЛІС зберігається стисненим: серія нулів = 0x00,<кількість 1..255>.
extern const uint8_t fpga_bitstream[];
extern const unsigned int fpga_bitstream_len; // довжина розпакованих даних

typedef struct {
    const uint8_t *p;
    uint8_t zeros;
} fpga_bs_t;

static inline void fpga_bs_init(fpga_bs_t *s) {
    s->p = fpga_bitstream;
    s->zeros = 0;
}

// Наступний байт розпакованого потоку.
static inline uint8_t fpga_bs_next(fpga_bs_t *s) {
    uint8_t b;
    if (s->zeros) {
        --s->zeros;
        return 0;
    }
    b = *s->p++;
    if (b) {
        return b;
    }
    s->zeros = (uint8_t)(*s->p++ - 1u);
    return 0;
}
