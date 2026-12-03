#pragma once

#include <stdint.h>

// Мова інтерфейсу. Тексти в коді англійські; при українській мові функція i18n_tr()
// підставляє переклад із таблиці (tools/i18n_uk.tsv), якщо для рядка він є.
enum {
    I18N_EN = 0,
    I18N_UK = 1,
    I18N_COUNT = 2,
};

void i18n_set_language(uint8_t lang);
uint8_t i18n_language(void);
const char *i18n_tr(const char *text);
