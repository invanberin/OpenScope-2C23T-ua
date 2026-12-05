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
static uint32_t snap_period_ns = 800u;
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
static uint32_t injected;
static int quiet = -1;
static char upstream_line[64];
static int upstream_calls;
void ui_inject_keys(uint32_t events) { injected |= events; }
void usb_cdc_set_quiet(uint8_t q) { quiet = q; }
void usb_cdc_upstream_command(const char *line) {
    ++upstream_calls;
    strncpy(upstream_line, line, sizeof(upstream_line) - 1);
}
static uint32_t take_injected(void) { uint32_t k = injected; injected = 0; return k; }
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
    o->sample_period_ns = snap_period_ns;
    o->frame_id = 42;
    o->min_raw[0] = 10; o->max_raw[0] = 250;
    o->valid = (uint8_t)scope_valid;
    if (scope_valid) {
        o->count = 300;
        for (int i = 0; i < 300; ++i) { o->samples[0][i] = (uint8_t)i; o->samples[1][i] = (uint8_t)(255 - i); }
    }
}


// --- u15 mocks ---
static uint16_t cal_bias[2][9], cal_rate[2][9];
static int cal_zero_started;
void ui_remote_cal_get(uint16_t b[2][9], uint16_t r[2][9]) {
    for (int c = 0; c < 2; ++c) for (int i = 0; i < 9; ++i) { b[c][i] = (uint16_t)(1800 + c * 100 + i); r[c][i] = 505; }
}
uint8_t ui_remote_cal_set(const uint16_t b[2][9], const uint16_t r[2][9]) {
    for (int c = 0; c < 2; ++c) for (int i = 0; i < 9; ++i) if (b[c][i] > 4095 || !r[c][i] || r[c][i] > 4095) return 2;
    memcpy(cal_bias, b, sizeof(cal_bias)); memcpy(cal_rate, r, sizeof(cal_rate));
    return 0;
}
uint8_t ui_remote_cal_zero_start(void) { return cal_zero_started++ ? 3 : 0; }
void ui_remote_cal_zero_status(ui_remote_cal_status_t *o) {
    memset(o, 0, sizeof(*o)); o->state = 1; o->range = 4; o->error_mask = 2;
    o->before_x10[0][0] = 34; o->before_x10[1][8] = -75; o->after_x10[0][0] = -2; o->after_x10[1][8] = 3;
}

// --- u14 mocks ---
const char *ui_remote_version(void) { return "v2026.10.1-u14"; }
void ui_remote_settings(uint8_t out[UI_REMOTE_SETTINGS_FIELDS]) { for (int i = 0; i < UI_REMOTE_SETTINGS_FIELDS; ++i) out[i] = (uint8_t)(i % 3); }

// --- u12 mocks ---
#include "../src/debuglog.h"
static uint16_t log_left = 20;
uint16_t dlog_count(void) { return log_left; }
uint16_t dlog_take_dropped(void) { return 3; }
uint16_t dlog_take(dlog_entry_t *out, uint16_t max) {
    uint16_t n = 0;
    while (n < max && log_left) { out[n].ms = 1000u + log_left; out[n].word = (4u << 24) | (1u << 9); ++n; --log_left; }
    return n;
}
uint32_t board_millis(void) { return 123456; }

// --- u10 mocks ---
static uint8_t raw_buf[4096];
const uint8_t *ui_remote_scope_raw(uint16_t *count, uint16_t *view_start, uint16_t *view_count, uint16_t *trig) {
    *view_start = 874; *view_count = 300; *trig = 1024;
    if (!scope_valid) { *count = 0; return 0; }
    for (int i = 0; i < 2048; ++i) { raw_buf[i * 2] = (uint8_t)i; raw_buf[i * 2 + 1] = (uint8_t)(i >> 3); }
    *count = 2048;
    return raw_buf;
}
static uint32_t tb_unit_ns = 200000u; // 2 ms/div
uint32_t ui_remote_timebase_unit_ns(void) { return tb_unit_ns; }
int32_t ui_remote_measure(uint8_t ch, uint8_t what, uint8_t *ok) {
    *ok = ch == 0;
    return what == UI_REMOTE_MEAS_FREQ ? 1000 : (what == UI_REMOTE_MEAS_VMIN ? -340 : 680);
}
static int run_state = -1, single_state = -1;
uint8_t ui_remote_set_running(uint8_t run, uint8_t single) { run_state = run; single_state = single; return 0; }
static ui_remote_gen_t gen = {0, 0, 16, 50, 33, 4000};
static int gen_mode_dmm;
uint8_t ui_remote_gen_wave_valid(uint8_t w) { return w < 16 && w != 7; }
const char *ui_remote_gen_wave_name(uint8_t w) {
    static const char *n[] = {"SINE", "RECT", "SAW", "HALF", "FULL", "P STEP", "R STEP", "EXP UP", "EXP DN", "DC",
                              "MULTI AUD", "SINK PLS", "LORENTZ", "TRIANGLE", "NOISE", "ARBITRARY"};
    return w < 16 ? n[w] : "";
}
void ui_remote_gen_get(ui_remote_gen_t *o) { *o = gen; }
uint8_t ui_remote_gen_set(const ui_remote_gen_t *in) {
    if (gen_mode_dmm) return 1;
    if (in->running > 1 || !ui_remote_gen_wave_valid(in->wave) || in->freq_hz < 1 || in->freq_hz > 2000000 ||
        in->duty_percent < 1 || in->duty_percent > 100 || in->amp_tenths_v < 1 || in->amp_tenths_v > 33) return 2;
    gen = *in; gen.wave_count = 16;
    return 0;
}
void board_timing_measure(board_timing_t *t) {
    t->cpu_khz = 144000; t->delay1_us = 1005; t->loop_avg_x10 = 213; t->loop_max_ms = 205; t->loops = 470;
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
    // upstream commands before a session go to upstream's handler, telemetry stays on
    run("VER?\n");
    CHECK(out_len == 0 && upstream_calls == 1 && strcmp(upstream_line, "VER?") == 0, "VER? before session -> upstream");
    run("KEY:OK\n");
    CHECK(upstream_calls == 2 && strcmp(upstream_line, "KEY:OK") == 0 && take_injected() == 0, "KEY:OK -> upstream");
    CHECK(quiet == -1, "no session yet: telemetry not muted");

    run("*IDN?\n");
    CHECK(quiet == 1, "first own command opens a session and mutes upstream telemetry");
    CHECK(out_is("F2C23T,OpenScope-USB-2,HW4.0\n"), "idn: %.*s", (int)out_len, out_buf);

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
    CHECK(take_injected() == KEY_OK, "key ok mask");
    CHECK(take_injected() == 0, "keys consumed");
    run("KEY F2_LONG\nKEY LEFT\n");
    CHECK(out_is("OK\nOK\n"), "two keys reply: %.*s", (int)out_len, out_buf);
    CHECK(take_injected() == (KEY_F2_LONG | KEY_LEFT), "two keys mask");
    run("KEY UP\nKEY DOWN\n");
    CHECK(out_is("OK\nOK\n"), "up/down reply");
    CHECK(take_injected() == (KEY_DOWN | KEY_UP), "up/down mask");
    run("KEY UP\n");
    CHECK(take_injected() == KEY_DOWN, "UP from PC = physical up = KEY_DOWN");
    run("KEY POWER\n");
    CHECK(out_is("ERR,UNKNOWN_KEY\n"), "power key must not be injectable");
    CHECK(take_injected() == 0, "no key from rejected command");

    run("MODE:SCOPE\n");
    CHECK(out_len == 0 && strcmp(upstream_line, "MODE:SCOPE") == 0, "MODE: inside a session still goes upstream");
    run("VER?\n");
    CHECK(out_len > 4 && memcmp(out_buf, "VER,", 4) == 0, "VER? inside a session answers here: %.*s", (int)out_len, out_buf);

    run("BOGUS\n");
    CHECK(out_is("ERR,UNKNOWN_COMMAND\n"), "bogus");

    // two commands split across polls and a long line
    run("DMM");
    CHECK(out_len == 0, "partial line must not answer");
    run("?\n");
    CHECK(out_is("DMM,1,4.985,V,1\n"), "split command");
    char longline[300]; // довший за буфер команди (256)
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
    const char *shdr = "BIN,SCOPE,600,1,0,300,800,42,1,1000,1,0,500,1,10,250,0,0\n";
    CHECK(out_len == strlen(shdr) + 600 + 1, "scope length %zu", out_len);
    CHECK(memcmp(out_buf, shdr, strlen(shdr)) == 0, "scope header: %.*s", (int)strlen(shdr), out_buf);
    CHECK(out_buf[strlen(shdr) + 0] == 0 && out_buf[strlen(shdr) + 299] == (uint8_t)299, "scope ch1");
    CHECK(out_buf[strlen(shdr) + 300] == 255 && out_buf[strlen(shdr) + 599] == (uint8_t)(255 - 299), "scope ch2");
    scope_valid = 0;
    run("SCOPE?\n");
    const char *ihdr = "BIN,SCOPE,0,0,0,0,800,42,1,1000,1,0,500,1,10,250,0,0\n\n";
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
    CHECK(out_is("DIAG,0,11,22,33,44,55,66,77,88,144000,1005,213,205,470\n"), "diag: %.*s", (int)out_len, out_buf);

    // u10: повний буфер
    scope_valid = 1;
    run("SCOPE:ALL?\n");
    {
        const char *ahdr = "BIN,SCOPEALL,4096,1,0,2048,800,42,1,1000,1,0,500,1,10,250,0,0,874,300,1024\n";
        size_t h = strlen(ahdr);
        CHECK(out_len == h + 4096 + 1, "scope all length %zu", out_len);
        CHECK(memcmp(out_buf, ahdr, h) == 0, "scope all header: %.*s", (int)h, out_buf);
        CHECK(out_buf[h + 5] == 5 && out_buf[h + 2047] == (uint8_t)2047, "scope all ch1 deinterleaved");
        CHECK(out_buf[h + 2048 + 16] == 2 && out_buf[h + 4095] == (uint8_t)(2047 >> 3), "scope all ch2 deinterleaved");
        CHECK(out_buf[out_len - 1] == '\n', "scope all trailer");
    }
    scope_valid = 0;
    run("SCOPE:ALL?\n");
    CHECK(out_is("BIN,SCOPEALL,0,0,0,0,800,42,1,1000,1,0,500,1,10,250,0,0,874,300,1024\n\n"), "scope all invalid: %.*s", (int)out_len, out_buf);
    scope_valid = 1;

    // u10: генератор
    run("GEN?\n");
    CHECK(out_is("GEN,0,0,4000,50,33,16\n"), "gen get: %.*s", (int)out_len, out_buf);
    run("GEN 1,13,1000,25,20\n");
    CHECK(out_is("OK\n") && gen.running == 1 && gen.wave == 13 && gen.freq_hz == 1000 && gen.duty_percent == 25 && gen.amp_tenths_v == 20, "gen set: %.*s", (int)out_len, out_buf);
    run("GEN 1,7,1000,25,20\n");
    CHECK(out_is("ERR,OUT_OF_RANGE\n"), "gen bad wave: %.*s", (int)out_len, out_buf);
    run("GEN 1,0,1000\n");
    CHECK(out_is("ERR,BAD_ARG\n"), "gen short: %.*s", (int)out_len, out_buf);
    gen_mode_dmm = 1;
    run("GEN 0,0,1000,50,33\n");
    CHECK(out_is("ERR,IN_DMM\n"), "gen in dmm: %.*s", (int)out_len, out_buf);
    gen_mode_dmm = 0;
    run("GEN:WAVES?\n");
    CHECK(out_len > 20 && memcmp(out_buf, "WAVES,0=SINE,1=RECT,", 20) == 0 && !strstr((char *)out_buf, ",7="), "gen waves: %.*s", (int)out_len, out_buf);

    // u10: SCPI
    run("*OPC?\n");
    CHECK(out_is("1\n"), "opc: %.*s", (int)out_len, out_buf);
    run(":MEAS:VPP? CHAN1\n");
    CHECK(out_is("680E-3\n"), "meas vpp: %.*s", (int)out_len, out_buf);
    run(":measure:vmin?\n");
    CHECK(out_is("-340E-3\n"), "meas vmin long form: %.*s", (int)out_len, out_buf);
    run("MEAS:FREQ? CHANNEL1\n");
    CHECK(out_is("1000E0\n"), "meas freq: %.*s", (int)out_len, out_buf);
    run(":MEAS:VAVG? CHAN1\n:MEAS:VAV?\n");
    CHECK(out_is("680E-3\n680E-3\n"), "meas vavg alias: %.*s", (int)out_len, out_buf);
    run(":MEAS:VPP? CHAN2\n");
    CHECK(out_is("9.9E37\n"), "meas missing: %.*s", (int)out_len, out_buf);
    run(":TIM:SCAL?\n");
    CHECK(out_is("200000E-8\n"), "timebase: %.*s", (int)out_len, out_buf);
    tb_unit_ns = 1000000000u; // 10 s/div: ns per division does not fit 32 bits
    run(":TIM:SCAL?\n");
    CHECK(out_is("1000000000E-8\n"), "timebase 10 s/div: %.*s", (int)out_len, out_buf);
    tb_unit_ns = 200000u;
    run(":CHAN1:SCAL?\n:CHANNEL1:COUPLING?\n:CHAN2:DISP?\n");
    CHECK(out_is("1000E-3\nDC\n1\n"), "channel queries: %.*s", (int)out_len, out_buf);
    run(":WAV:SOUR CHAN2\n:WAV:SOUR?\n");
    CHECK(out_is("CHAN2\n"), "wave source: %.*s", (int)out_len, out_buf);
    run(":WAV:DATA?\n");
    CHECK(out_len == 6 + 2048 + 1 && memcmp(out_buf, "#42048", 6) == 0 && out_buf[6 + 16] == 2, "wave data: %zu", out_len);
    run(":WAV:SOUR CHAN1\n:WAV:PRE?\n");
    CHECK(out_is("0,0,2048,1,800E-9,-81920E-8,0,37700E-6,0,128\n"), "preamble: %.*s", (int)out_len, out_buf);
    snap_period_ns = 2000000u; // 50 ms/div: 1024 x 2 ms = 2.048 s, more than 32-bit ns
    run(":WAV:PRE?\n");
    CHECK(out_is("0,0,2048,1,2000000E-9,-204800000E-8,0,37700E-6,0,128\n"), "preamble 50 ms/div: %.*s", (int)out_len, out_buf);
    snap_period_ns = 800u;
    run(":RUN\n");
    CHECK(out_len == 0 && run_state == 1 && single_state == 0, "run is silent");
    run(":SING\n");
    CHECK(out_len == 0 && run_state == 1 && single_state == 1, "single");
    run(":STOP\n");
    CHECK(out_len == 0 && run_state == 0, "stop");
    run(":SOUR:FUNC TRIANGLE\n:SOUR:FREQ 2.5E3\n:SOUR:VOLT 1.5\n:SOUR:DCYC 30\n:OUTP ON\n");
    CHECK(out_len == 0 && gen.wave == 13 && gen.freq_hz == 2500 && gen.amp_tenths_v == 15 && gen.duty_percent == 30 && gen.running == 1,
          "scpi gen set: w%d f%u a%d d%d r%d", gen.wave, gen.freq_hz, gen.amp_tenths_v, gen.duty_percent, gen.running);
    run(":SOUR:FUNC?\n:SOUR:FREQ?\n:SOUR:VOLT?\n:OUTP?\n");
    CHECK(out_is("TRIANGLE\n2500E0\n15E-1\n1\n"), "scpi gen get: %.*s", (int)out_len, out_buf);
    run(":SOUR:FUNC 3\n:SOUR:FUNC?\n");
    CHECK(out_is("HALF\n"), "scpi func by number: %.*s", (int)out_len, out_buf);
    run(":SOUR:FREQ 5E6\n:SYST:ERR?\n:SYST:ERR?\n");
    CHECK(out_is("-222,\"Data out of range\"\n0,\"No error\"\n"), "scpi range error: %.*s", (int)out_len, out_buf);
    run(":BOGUS:CMD\n:SYST:ERR?\n");
    CHECK(out_is("-113,\"Undefined header\"\n"), "scpi bogus: %.*s", (int)out_len, out_buf);
    run(":DMM:READ?\n:DMM:UNIT?\n");
    CHECK(out_is("4.985\nV\n"), "scpi dmm: %.*s", (int)out_len, out_buf);

    // u15: калібрування
    run("CAL?\n");
    CHECK(out_len > 10 && memcmp(out_buf, "CAL,1800,1801,", 14) == 0 && strstr((char *)out_buf, ",1908,505,"), "cal get: %.*s", (int)out_len, out_buf);
    {
        char cmd[260] = "CAL:SET ";
        for (int i = 0; i < 36; ++i) { char n[8]; snprintf(n, sizeof n, i ? ",%d" : "%d", i < 18 ? 2000 + i : 500); strcat(cmd, n); }
        strcat(cmd, "\n");
        run(cmd);
        CHECK(out_is("OK\n") && cal_bias[0][0] == 2000 && cal_bias[1][8] == 2017 && cal_rate[1][8] == 500, "cal set: %.*s", (int)out_len, out_buf);
        cmd[8] = '9'; cmd[9] = '9'; cmd[10] = '9'; cmd[11] = '9';     // перше значення 9999 - поза межами
        run(cmd);
        CHECK(out_is("ERR,OUT_OF_RANGE\n"), "cal set range: %.*s", (int)out_len, out_buf);
    }
    run("CAL:SET 1,2,3\n");
    CHECK(out_is("ERR,BAD_ARG\n"), "cal set short: %.*s", (int)out_len, out_buf);
    run("CAL:ZERO\nCAL:ZERO\n");
    CHECK(out_is("OK\nERR,BUSY\n"), "cal zero start: %.*s", (int)out_len, out_buf);
    run("CAL:ZERO?\n");
    CHECK(out_len > 20 && memcmp(out_buf, "CALZERO,1,4,2,34,", 17) == 0 && strstr((char *)out_buf, ",-75,-2,") && strstr((char *)out_buf, ",3\n"),
          "cal zero status: %.*s", (int)out_len, out_buf);

    // u14
    run("VER?\nSETTINGS?\n");
    CHECK(out_is("VER,v2026.10.1-u14\nSETTINGS,0,1,2,0,1,2,0\n"), "ver/settings: %.*s", (int)out_len, out_buf);

    // u12: журнал
    run("LOG?\n");
    {
        const char *lh = "BIN,LOG,160,20,123456,3,128\n";
        size_t h = strlen(lh);
        CHECK(out_len == h + 160 + 1 && memcmp(out_buf, lh, h) == 0, "log header: %.*s", (int)h, out_buf);
        CHECK(out_buf[h] == (uint8_t)(1020 & 0xFF) && out_buf[h + 7] == 4 && out_buf[h + 5] == 2, "log entry bytes");
        CHECK(out_buf[h + 8 * 19] == (uint8_t)1001 && out_buf[out_len - 1] == '\n', "log last entry");
    }
    run("LOG?\n");
    CHECK(out_is("BIN,LOG,0,0,123456,3,128\n\n"), "log empty: %.*s", (int)out_len, out_buf);

    // port closed: nothing is parsed or answered
    connected = 0;
    run("DMM?\n");
    CHECK(out_len == 0, "closed port must stay silent");
    run("KEY:MENU\n");
    CHECK(strcmp(upstream_line, "KEY:MENU") == 0, "upstream commands work without DTR");

    if (failures) {
        printf("%d check(s) failed\n", failures);
        return 1;
    }
    printf("remote protocol: all checks passed\n");
    return 0;
}
