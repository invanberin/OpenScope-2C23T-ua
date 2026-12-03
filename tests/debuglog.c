// Хостовий тест кільцевого журналу (src/debuglog.c).
#include "../src/debuglog.h"

#include <stdio.h>

static uint32_t fake_ms;
uint32_t board_millis(void) { return fake_ms; }

static int failures;
#define CHECK(c, m) do { if (!(c)) { printf("FAIL: %s\n", m); ++failures; } } while (0)

int main(void) {
    dlog_entry_t out[DLOG_CAPACITY];

    CHECK(dlog_count() == 0 && dlog_take(out, 10) == 0, "порожній");
    for (uint32_t i = 0; i < 5; ++i) {
        fake_ms = 100 + i;
        dlog(DLOG_KEY_EVENT, i);
    }
    CHECK(dlog_count() == 5, "5 записів");
    CHECK(dlog_take(out, 2) == 2 && out[0].ms == 100 && (out[0].word >> 24) == DLOG_KEY_EVENT && (out[1].word & 0xFFFFFF) == 1, "перші два по порядку");
    CHECK(dlog_take(out, 10) == 3 && out[2].ms == 104, "решта");
    for (uint32_t i = 0; i < DLOG_CAPACITY + 7; ++i) {
        fake_ms = 1000 + i;
        dlog(DLOG_LOOP_LONG, 0x1234567u);
    }
    CHECK(dlog_count() == DLOG_CAPACITY, "повний буфер");
    CHECK(dlog_take_dropped() == 7 && dlog_take_dropped() == 0, "загублено 7, лічильник скинуто");
    CHECK(dlog_take(out, DLOG_CAPACITY) == DLOG_CAPACITY && out[0].ms == 1007 && out[DLOG_CAPACITY - 1].ms == 1000 + DLOG_CAPACITY + 6, "лишились найновіші");
    CHECK((out[0].word & 0xFFFFFF) == 0x234567u, "дані обрізано до 24 біт");
    if (failures) {
        return 1;
    }
    printf("debuglog: all checks passed\n");
    return 0;
}
