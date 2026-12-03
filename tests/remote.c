// Host-side test of the USB COM port command protocol (src/remote.c) with
// mocked UI, multimeter, display and USB layers.
#include "../src/remote.h"

#include "../src/board.h"
#include "../src/display.h"
#include "../src/dmm.h"
#include "../src/ui.h"
#include "../src/usb_cdc.h"

#include <stdio.h>
#include <string.h>

static uint8_t in_buf[4096];
static size_t in_len, in_pos;
static uint8_t out_buf[400000];
static size_t out_len;
static uint16_t fb[LCD_WIDTH * LCD_HEIGHT];
static int connected = 1;
static uint8_t last_dmm_mode_set = 255;
static ui_remote_state_t fake_state = {0, 0, 1, 0};
static int scope_valid = 1;
static int16_t cfg_last[UI_REMOTE_CFG_FIELDS];
static int cfg_mode = 0; // 0 ok, 1 not in scope, 2 range
void ui_remote_scope_cfg_get(ui_remote_cfg_t *o) {
    static const int16_t init[UI_REMOTE_CFG_FIELDS] = {4, 0, 1, 0, 128, -5, 1, 0, 3, 1, 12, 1, 1, 4, 0, -7};
    for (int i = 0; i < UI_REMOTE_CFG_FIELDS; ++i) o->v[i] = init[i];
    o->running = 1; o->timebase_count = 26; o->vdiv_count = 9;
}
uint8_t ui_remote_scope_cfg_set(const int16_t v[UI_REMOTE_CFG_FIELDS]) {
    for (int i = 0; i < UI_REMOTE_CFG_FIELDS; ++i) cfg_last[i] = v[i];
    return (uint8_t)cfg_mode;
}

uint8_t usb_cdc_connected(void) { return (uint8_t)connected; }
uint16_t usb_cdc_read(uint8_t *dst, uint16_t max) {
    uint16_t n = 0;
    while (n < max && in_pos < in_len) dst[n++] = in_buf[in_pos++];
    return n;
}
uint8_t usb_cdc_write(const uint8_t *src, uint16_t len, uint16_t timeout_ms) {
    (void)timeout_ms;
    memcpy(out_buf + out_len, src, len);
    out_len += len;
    return 1;
}
void usb_cdc_poll(void) {}
void usb_cdc_diag(uint16_t out[USB_CDC_DIAG_COUNT]) { for (int i = 0; i < USB_CDC_DIAG_COUNT; ++i) out[i] = (uint16_t)(i * 11); }
const uint16_t *lcd_framebuffer(void) { return fb; }
const char *dmm_value_text(void) { return "4.985"; }
const char *dmm_unit_text(void) { return "V"; }
uint8_t dmm_reading_is_real(void) { return 1; }
void ui_remote_keepalive(void) {}
void ui_remote_get_state(ui_remote_state_t *o) { *o = fake_state; }
uint8_t ui_remote_set_dmm_mode(uint8_t m) { last_dmm_mode_set = m; return m <= 6; }
void ui_remote_scope_snapshot(ui_remote_scope_t *o) {
    memset(o, 0, sizeof(*o));
    o->display = 0;
    o->enabled[0] = 1; o->enabled[1] = 0;
    o->dc[0] = 1; o->dc[1] = 1;
    o->vdiv_mv[0] = 1000; o->vdiv_mv[1] = 500;
    o->sample_period_ns = 800;
    o->frame_id = 42;
    o->valid = (uint8_t)scope_valid;
    if (scope_valid) {
        o->count = 300;
        for (int i = 0; i < 300; ++i) { o->samples[0][i] = (uint8_t)i; o->samples[1][i] = (uint8_t)(255 - i); }
    }
}

static int failures;
#define CHECK(cond, ...) do { if (!(cond)) { printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); ++failures; } } while (0)

static void run(const char *text) {
    in_len = strlen(text);
    memcpy(in_buf, text, in_len);
    in_pos = 0;
    out_len = 0;
    for (int i = 0; i < 20; ++i) remote_poll();
}
static int out_is(const char *expect) {
    return out_len == strlen(expect) && memcmp(out_buf, expect, out_len) == 0;
}

int main(void) {
    run("*IDN?\n");
    CHECK(out_is("F2C23T,OpenScope-USB-1,HW4.0\n"), "idn: %.*s", (int)out_len, out_buf);

    run("state?\r\n");
    CHECK(out_is("STATE,0,0,1,0\n"), "state: %.*s", (int)out_len, out_buf);

    run("DMM?\n");
    CHECK(out_is("DMM,1,4.985,V,1\n"), "dmm: %.*s", (int)out_len, out_buf);

    run("DMM:MODE 2\n");
    CHECK(out_is("OK\n") && last_dmm_mode_set == 2, "dmm mode: %.*s", (int)out_len, out_buf);
    run("DMM:MODE 9\n");
    CHECK(out_is("ERR,NOT_IN_DMM\n"), "dmm mode 9: %.*s", (int)out_len, out_buf);
    run("DMM:MODE x\n");
    CHECK(out_is("ERR,BAD_ARG\n"), "dmm mode x: %.*s", (int)out_len, out_buf);

    run("KEY ok\n");
    CHECK(out_is("OK\n"), "key ok reply");
    CHECK(remote_take_keys() == KEY_OK, "key ok mask");
    CHECK(remote_take_keys() == 0, "keys consumed");
    run("KEY F2_LONG\nKEY LEFT\n");
    CHECK(out_is("OK\nOK\n"), "two keys reply: %.*s", (int)out_len, out_buf);
    CHECK(remote_take_keys() == (KEY_F2_LONG | KEY_LEFT), "two keys mask");
    run("KEY POWER\n");
    CHECK(out_is("ERR,UNKNOWN_KEY\n"), "power key must not be injectable");
    CHECK(remote_take_keys() == 0, "no key from rejected command");

    run("BOGUS\n");
    CHECK(out_is("ERR,UNKNOWN_COMMAND\n"), "bogus");

    // two commands split across polls and a long line
    run("DMM");
    CHECK(out_len == 0, "partial line must not answer");
    run("?\n");
    CHECK(out_is("DMM,1,4.985,V,1\n"), "split command");
    char longline[200];
    memset(longline, 'A', sizeof(longline) - 2);
    longline[sizeof(longline) - 2] = '\n';
    longline[sizeof(longline) - 1] = 0;
    run(longline);
    CHECK(out_is("ERR,LINE_TOO_LONG\n"), "long line: %.*s", (int)out_len, out_buf);

    // screen
    for (size_t i = 0; i < sizeof(fb) / sizeof(fb[0]); ++i) fb[i] = (uint16_t)(i * 7u + 3u);
    run("SCREEN?\n");
    const char *hdr = "BIN,SCREEN,153600,320,240,RGB565LE\n";
    CHECK(out_len == strlen(hdr) + 153600 + 1, "screen length %zu", out_len);
    CHECK(memcmp(out_buf, hdr, strlen(hdr)) == 0, "screen header");
    CHECK(memcmp(out_buf + strlen(hdr), fb, 153600) == 0, "screen payload equals framebuffer");
    CHECK(out_buf[out_len - 1] == '\n', "screen trailer");

    // scope
    run("SCOPE?\n");
    const char *shdr = "BIN,SCOPE,600,1,0,300,800,42,1,1000,1,0,500,1\n";
    CHECK(out_len == strlen(shdr) + 600 + 1, "scope length %zu", out_len);
    CHECK(memcmp(out_buf, shdr, strlen(shdr)) == 0, "scope header: %.*s", (int)strlen(shdr), out_buf);
    CHECK(out_buf[strlen(shdr) + 0] == 0 && out_buf[strlen(shdr) + 299] == (uint8_t)299, "scope ch1");
    CHECK(out_buf[strlen(shdr) + 300] == 255 && out_buf[strlen(shdr) + 599] == (uint8_t)(255 - 299), "scope ch2");
    scope_valid = 0;
    run("SCOPE?\n");
    const char *ihdr = "BIN,SCOPE,0,0,0,0,800,42,1,1000,1,0,500,1\n\n";
    CHECK(out_is(ihdr), "invalid scope: %.*s", (int)out_len, out_buf);

    // oscilloscope settings
    run("SCOPECFG?\n");
    CHECK(out_is("SCOPECFG,4,0,1,0,128,-5,1,0,3,1,12,1,1,4,0,-7,1,26,9\n"), "cfg get: %.*s", (int)out_len, out_buf);
    run("scopecfg 7,2,2,1,200,-120,1,1,8,0,-30,0,0,0,1,99\n");
    CHECK(out_is("OK\n"), "cfg set: %.*s", (int)out_len, out_buf);
    CHECK(cfg_last[0] == 7 && cfg_last[1] == 2 && cfg_last[5] == -120 && cfg_last[10] == -30 && cfg_last[15] == 99, "cfg values");
    run("SCOPECFG 1,2,3\n");
    CHECK(out_is("ERR,BAD_ARG\n"), "cfg short: %.*s", (int)out_len, out_buf);
    run("SCOPECFG 7,2,2,1,200,-120,1,1,8,0,-30,0,0,0,1,x\n");
    CHECK(out_is("ERR,BAD_ARG\n"), "cfg junk: %.*s", (int)out_len, out_buf);
    run("SCOPECFG 7,2,2,1,200,-120,1,1,8,0,-30,0,0,0,1,9,4\n");
    CHECK(out_is("ERR,BAD_ARG\n"), "cfg too many: %.*s", (int)out_len, out_buf);
    cfg_mode = 1;
    run("SCOPECFG 7,2,2,1,200,-120,1,1,8,0,-30,0,0,0,1,9\n");
    CHECK(out_is("ERR,NOT_IN_SCOPE\n"), "cfg not in scope: %.*s", (int)out_len, out_buf);
    cfg_mode = 2;
    run("SCOPECFG 7,2,2,1,200,-120,1,1,8,0,-30,0,0,0,1,9\n");
    CHECK(out_is("ERR,OUT_OF_RANGE\n"), "cfg range: %.*s", (int)out_len, out_buf);
    cfg_mode = 0;

    run("diag?\n");
    CHECK(out_is("DIAG,0,11,22,33,44,55,66,77,88\n"), "diag: %.*s", (int)out_len, out_buf);

    // port closed: nothing is parsed or answered
    connected = 0;
    run("DMM?\n");
    CHECK(out_len == 0, "closed port must stay silent");

    if (failures) {
        printf("%d check(s) failed\n", failures);
        return 1;
    }
    printf("remote protocol: all checks passed\n");
    return 0;
}
