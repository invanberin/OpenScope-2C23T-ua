// Хост-рендерер екранів: компілюється разом з src/ui.c, src/font.c, src/i18n.c з підміненою
// апаратурою. Малює екрани в сирі кадри RGB565 (потім tools/raw2png.py).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "arb_csv.h"
#include "board.h"
#include "display.h"
#include "dmm.h"
#include "fft.h"
#include "font.h"
#include "fw_update.h"
#include "i18n.h"
#include "scope.h"
#include "settings.h"
#include "siggen.h"
#include "ui.h"
#include "usb_msc.h"

static uint16_t fb[LCD_WIDTH * LCD_HEIGHT];

// ---- дисплей ----
static void px(int x, int y, uint16_t c) {
    if (x >= 0 && y >= 0 && x < (int)LCD_WIDTH && y < (int)LCD_HEIGHT) fb[y * LCD_WIDTH + x] = c;
}
void lcd_init(void) {}
void lcd_display_on(void) {}
void lcd_render(lcd_render_fn_t render, void *ctx) { render(ctx); }
void lcd_fill(uint16_t c) { for (unsigned i = 0; i < LCD_WIDTH * LCD_HEIGHT; ++i) fb[i] = c; }
void lcd_rect(uint16_t x, uint16_t y, uint16_t w, uint16_t h, uint16_t c) {
    for (unsigned j = 0; j < h; ++j) for (unsigned i = 0; i < w; ++i) px(x + i, y + j, c);
}
void lcd_frame(uint16_t x, uint16_t y, uint16_t w, uint16_t h, uint16_t c) {
    lcd_rect(x, y, w, 1, c); lcd_rect(x, y + h - 1, w, 1, c);
    lcd_rect(x, y, 1, h, c); lcd_rect(x + w - 1, y, 1, h, c);
}
void lcd_line(int16_t x0, int16_t y0, int16_t x1, int16_t y1, uint16_t c) {
    int dx = abs(x1 - x0), sx = x0 < x1 ? 1 : -1, dy = -abs(y1 - y0), sy = y0 < y1 ? 1 : -1, e = dx + dy;
    for (;;) { px(x0, y0, c); if (x0 == x1 && y0 == y1) break; int e2 = 2 * e;
        if (e2 >= dy) { e += dy; x0 += sx; } if (e2 <= dx) { e += dx; y0 += sy; } }
}
uint16_t lcd_text_width(const char *t, uint8_t s) {
    uint16_t w = 0; t = i18n_tr(t);
    while (*t) { (void)font_utf8_next(&t); w += 6u * s; }
    return w;
}
static void glyph_at(uint16_t x, uint16_t y, uint16_t cp, uint16_t fg, int has_bg, uint16_t bg, uint8_t s) {
    const uint8_t *g = font_glyph(cp);
    if (has_bg) lcd_rect(x, y, 6u * s, 8u * s, bg);
    for (int r = 0; r < 7; ++r) for (int c = 0; c < 5; ++c) if (g[c] & (1u << r)) lcd_rect(x + c * s, y + r * s, s, s, fg);
}
void lcd_text(uint16_t x, uint16_t y, const char *t, uint16_t fg, uint16_t bg, uint8_t s) {
    t = i18n_tr(t);
    while (*t) { glyph_at(x, y, font_utf8_next(&t), fg, 1, bg, s); x += 6u * s; }
}
void lcd_text_transparent(uint16_t x, uint16_t y, const char *t, uint16_t fg, uint8_t s) {
    t = i18n_tr(t);
    while (*t) { glyph_at(x, y, font_utf8_next(&t), fg, 0, 0, s); x += 6u * s; }
}
void lcd_text_center(uint16_t x, uint16_t y, uint16_t w, const char *t, uint16_t fg, uint16_t bg, uint8_t s) {
    uint16_t tw = lcd_text_width(t, s);
    while (s > 1u && (uint16_t)(tw + 4u) > w) { --s; tw = lcd_text_width(t, s); }
    lcd_text(tw >= w ? x : (uint16_t)(x + (w - tw) / 2u), y, t, fg, bg, s);
}
const uint16_t *lcd_framebuffer(void) { return fb; }

// ---- решта апаратури (заглушки) ----
uint8_t arb_file_count(void) { return 0; }
const char *arb_file_name(uint8_t i) { (void)i; return ""; }
uint16_t arb_file_sample_count(uint8_t i) { (void)i; return 0; }
uint8_t arb_load_file(uint8_t i, uint8_t *b, uint16_t m) { (void)i; (void)b; (void)m; return 0; }
uint8_t arb_scan_files(void) { return 0; }
void compute_fft(const float *a, float *b, uint8_t w) { (void)a; (void)b; (void)w; }
void compute_fft_bin(const float *a, uint8_t w, uint16_t bin, float *re, float *im) { (void)a; (void)w; (void)bin; (void)re; (void)im; }
uint8_t battery_is_charging(void) { return 1; }
uint16_t battery_millivolts(void) { return 4000; }
uint8_t battery_percent(void) { return 86; }
void battery_update(void) {}
void battery_update_charging_status(void) {}
void board_backlight_set_level(uint8_t p) { (void)p; }
void board_buzzer_set_volume(uint8_t p) { (void)p; }
uint32_t load_counter_read(void) { return 0; }
uint32_t board_millis(void) { return 0; }
uint32_t board_cycles(void) { return 0; }
void dlog(uint8_t type, uint32_t data) { (void)type; (void)data; }
uint32_t load_counter_elapsed(uint32_t a, uint32_t b) { (void)a; (void)b; return 0; }
uint8_t dmm_has_reading(void) { return 1; }
void dmm_hw4_set_mode_gate(uint8_t a) { (void)a; }
void dmm_pause(void) {}
uint8_t dmm_reading_is_real(void) { return 1; }
void dmm_reenter(uint8_t m) { (void)m; }
void dmm_set_mode(uint8_t m) { (void)m; }
const char *dmm_unit_text(void) { return "V"; }
int32_t dmm_value_fixed_units(void) { return 12346; }
uint8_t dmm_value_is_numeric(void) { return 1; }
int32_t dmm_value_milli_units(void) { return 12346; }
const char *dmm_value_text(void) { return "12.346"; }
void fw_update_status(fw_update_status_t *s) { memset(s, 0, sizeof(*s)); }
void scope_hw_arm(void) {}
uint8_t scope_hw_capture(uint8_t *d, uint16_t l, uint8_t t) { (void)d; (void)l; (void)t; return 0; }
uint8_t scope_hw_capture_point(uint8_t s[2], uint8_t t) { (void)s; (void)t; return 0; }
uint8_t scope_hw_enabled(void) { return 0; }
uint8_t scope_hw_ready(void) { return 0; }
void scope_hw_set_offsets(uint16_t a, uint16_t b) { (void)a; (void)b; }
void scope_hw_slow_start(uint8_t t) { (void)t; }
void scope_hw_slow_stop(void) {}
void siggen_configure(uint8_t e, uint8_t w, uint32_t f, uint8_t d, uint8_t a) { (void)e; (void)w; (void)f; (void)d; (void)a; }
void siggen_set_arb_waveform(const uint8_t *s, uint16_t c) { (void)s; (void)c; }
void siggen_set_frequency(uint32_t f) { (void)f; }
void siggen_shutdown(void) {}
uint8_t usb_msc_store_screenshot(void) { return 0; }
void usb_msc_apply_mode(uint8_t m) { (void)m; }
void settings_flush(void) {}
void settings_note(const settings_state_t *s) { (void)s; }
uint8_t settings_load(settings_state_t *s) {
    memset(s, 0, sizeof(*s));
    s->dmm_mode = 1; s->beep_level = 2; s->brightness_level = 2; s->startup_screen = 1;
    s->scope_timebase = 4; s->scope_trigger_source = 1; s->scope_trigger_level = 128; s->scope_active_ch = 1;
    s->scope_ch_enabled[0] = s->scope_ch_enabled[1] = 1; s->scope_vdiv[0] = s->scope_vdiv[1] = 3;
    s->scope_coupling_dc[0] = s->scope_coupling_dc[1] = 1; s->scope_measure_visible = 1;
    s->scope_measure_mask[0] = 0x07; s->scope_measure_mask[1] = 0x07;
    s->siggen_amp_tenths_v = 33; s->siggen_freq_hz = 4000; s->siggen_duty_percent = 50; s->siggen_running = 0;
    s->siggen_param = 1; s->scope_fft_window = 0; s->bode_steps = 40; s->bode_start_hz = 100; s->bode_stop_hz = 100000;
    s->siggen_sweep_ms = 1000; s->siggen_sweep_start_hz = 100; s->siggen_sweep_stop_hz = 10000; s->siggen_fm_freq_hz = 5;
    return 1;
}

void scope_hw_configure_channels(uint8_t a, uint8_t b, uint8_t c, uint8_t d, uint8_t e, uint16_t f, uint16_t g) {
    (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g;
}
uint8_t scope_hw_slow_snapshot(uint8_t *a, uint8_t *b, uint16_t m, uint16_t *c, uint16_t *s) {
    (void)a; (void)b; (void)m; (void)c; (void)s; return 0;
}
boot_export_result_t usb_msc_export_bootloader(const char *v, boot_export_progress_fn_t p) {
    (void)v; (void)p; return BOOT_EXPORT_OK;
}
void *memcpy_unused;

static void dump(const char *tag) {
    char name[128];
    snprintf(name, sizeof name, "%s/%s.rgb565", getenv("OUT") ? getenv("OUT") : ".", tag);
    FILE *f = fopen(name, "wb");
    if (f) { fwrite(fb, 2, LCD_WIDTH * LCD_HEIGHT, f); fclose(f); }
}

static void press(uint32_t key) {
    ui_handle_keys(key);
    for (int i = 0; i < 12; ++i) ui_tick(20);
}

static const struct { const char *name; uint32_t key; } key_names[] = {
    {"MOVE", KEY_MOVE}, {"F2", KEY_F2}, {"F3", KEY_F3}, {"F4", KEY_F4}, {"AUTO", KEY_AUTO},
    {"MENU", KEY_MENU}, {"LEFT", KEY_LEFT}, {"RIGHT", KEY_RIGHT}, {"UP", KEY_UP}, {"DOWN", KEY_DOWN},
    {"OK", KEY_OK}, {"CH1", KEY_CH1}, {"CH2", KEY_CH2}, {"SAVE", KEY_SAVE},
    {"MOVE_LONG", KEY_MOVE_LONG}, {"F2_LONG", KEY_F2_LONG}, {"F3_LONG", KEY_F3_LONG},
    {"AUTO_LONG", KEY_AUTO_LONG}, {"SAVE_LONG", KEY_SAVE_LONG}, {"F4_LONG", KEY_F4_LONG},
    {"CH1_LONG", KEY_CH1_LONG},
};

// Сценарій зі stdin: "key ИМ'Я..." натискає клавіші, "dump назва" зберігає кадр, "tick N" - час.
int main(int argc, char **argv) {
    uint8_t lang = argc > 1 && argv[1][0] == 'u' ? 1u : 0u;
    char line[256];
    i18n_set_language(lang);
    ui_init();
    for (int i = 0; i < 12; ++i) ui_tick(20);
    while (fgets(line, sizeof line, stdin)) {
        char *cmd = strtok(line, " \t\r\n");
        if (!cmd || cmd[0] == '#') continue;
        if (!strcmp(cmd, "dump")) {
            char *name = strtok(0, " \t\r\n");
            char tag[128];
            snprintf(tag, sizeof tag, "%s_%s", lang ? "uk" : "en", name);
            dump(tag);
        } else if (!strcmp(cmd, "tick")) {
            int n = atoi(strtok(0, " \t\r\n"));
            for (int i = 0; i < n; ++i) ui_tick(20);
        } else if (!strcmp(cmd, "key")) {
            char *k;
            while ((k = strtok(0, " \t\r\n"))) {
                int found = 0;
                for (unsigned i = 0; i < sizeof key_names / sizeof key_names[0]; ++i)
                    if (!strcmp(k, key_names[i].name)) { press(key_names[i].key); found = 1; }
                if (!found) fprintf(stderr, "невідома клавіша %s\n", k);
            }
        }
    }
    return 0;
}
