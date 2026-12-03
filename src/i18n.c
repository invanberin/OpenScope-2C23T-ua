#include "i18n.h"

static uint8_t i18n_lang;

typedef struct {
    const char *en;
    const char *uk;
} i18n_entry_t;

// Відсортовано за en (побайтово); створюється tools/gen_i18n.py з tools/i18n_uk.tsv.
#include "i18n_table.inc"

void i18n_set_language(uint8_t lang) {
    i18n_lang = lang < I18N_COUNT ? lang : I18N_EN;
}

uint8_t i18n_language(void) {
    return i18n_lang;
}

static int i18n_compare(const char *a, const char *b) {
    while (*a && *a == *b) {
        ++a;
        ++b;
    }
    return (int)(uint8_t)*a - (int)(uint8_t)*b;
}

const char *i18n_tr(const char *text) {
    uint16_t lo = 0;
    uint16_t hi = (uint16_t)(sizeof(i18n_table) / sizeof(i18n_table[0]));

    if (i18n_lang != I18N_UK || !text || !*text) {
        return text;
    }
    while (lo < hi) {
        uint16_t mid = (uint16_t)((lo + hi) / 2u);
        int c = i18n_compare(text, i18n_table[mid].en);

        if (c == 0) {
            return i18n_table[mid].uk;
        }
        if (c < 0) {
            hi = mid;
        } else {
            lo = (uint16_t)(mid + 1u);
        }
    }
    return text;
}
