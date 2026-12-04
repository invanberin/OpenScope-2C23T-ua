// Fork: the Ukrainian string table (tools/i18n_uk.tsv -> src/i18n_table.inc).
#include "../src/i18n.c"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    const unsigned n = (unsigned)(sizeof(i18n_table) / sizeof(i18n_table[0]));

    // Binary search needs the keys in strict byte order.
    for (unsigned i = 1; i < n; ++i) {
        assert(i18n_compare(i18n_table[i - 1].en, i18n_table[i].en) < 0);
    }
    assert(i18n_language() == I18N_EN);
    assert(!strcmp(i18n_tr("Settings"), "Settings"));
    i18n_set_language(I18N_UK);
    assert(!strcmp(i18n_tr("Settings"), "\xD0\x9D\xD0\xB0\xD0\xBB\xD0\xB0\xD1\x88\xD1\x82\xD1\x83\xD0\xB2\xD0\xB0\xD0\xBD\xD0\xBD\xD1\x8F"));
    for (unsigned i = 0; i < n; ++i) {
        assert(i18n_tr(i18n_table[i].en) == i18n_table[i].uk);
    }
    // Only whole strings match; anything else is drawn as it is.
    assert(!strcmp(i18n_tr("Settings "), "Settings "));
    assert(!strcmp(i18n_tr("CH1"), "CH1"));
    assert(i18n_tr("") != 0 && !*i18n_tr(""));
    i18n_set_language(7);
    assert(i18n_language() == I18N_EN);
    printf("i18n: %u strings, sorted, all found\n", n);
    return 0;
}
