#include "remote.h"

#include "app_config.h"
#include "board.h"
#include "debuglog.h"
#include "display.h"
#include "dmm.h"
#include "ui.h"
#include "usb_cdc.h"

#include <stdint.h>

// Protocol: the host sends one ASCII command per line ("\n" terminated, case
// insensitive). The device answers with one ASCII line, or with a binary block:
//
//   BIN,<name>,<payload bytes>,<fields...>\n  <payload>  \n
//
// Replies never start before a command, so the port stays quiet unless asked.
//
// On current upstream the port also carries upstream's own protocol (MODE:, KEY:, GEN:, VER?, UPD?,
// SHOT, SCOPE:..., BENCH:...) and its unsolicited telemetry. Those lines are passed to upstream's
// handler. The first line handled here opens a session: upstream telemetry is muted until the host
// drops DTR, so binary replies are never interleaved with it. Inside a session VER? answers in this
// protocol's format; before one it goes to upstream.

#define REMOTE_FW_TAG "OpenScope-USB-2"
#define REMOTE_WRITE_TIMEOUT_MS 1000u

typedef struct {
    const char *name;
    uint32_t key;
} remote_key_t;

static const remote_key_t remote_keys[] = {
    {"MOVE", KEY_MOVE},   {"F2", KEY_F2},       {"F3", KEY_F3},     {"F4", KEY_F4},
    {"AUTO", KEY_AUTO},   {"MENU", KEY_MENU},   {"LEFT", KEY_LEFT}, {"RIGHT", KEY_RIGHT},
    // Кнопки з ПК називаються за фізичними кнопками приладу: на HW V0.4 фізична ВГОРУ = KEY_DOWN.
    {"UP", KEY_DOWN},     {"DOWN", KEY_UP},     {"OK", KEY_OK},     {"CH1", KEY_CH1},
    {"CH2", KEY_CH2},     {"SAVE", KEY_SAVE},
    {"MOVE_LONG", KEY_MOVE_LONG}, {"F2_LONG", KEY_F2_LONG}, {"F3_LONG", KEY_F3_LONG},
    {"F4_LONG", KEY_F4_LONG},     {"AUTO_LONG", KEY_AUTO_LONG},
    {"SAVE_LONG", KEY_SAVE_LONG}, {"CH1_LONG", KEY_CH1_LONG},
};

static char cmd_buf[256]; // u15: CAL:SET із 36 числами довший за 128
static uint16_t cmd_len;
static uint8_t cmd_overflow;
static uint8_t session;
static uint32_t last_byte_ms;
static ui_remote_scope_t scope_snapshot;

// --- tiny formatting helpers (no libc in this firmware) ---------------------

static char *put_str(char *p, const char *s) {
    while (*s) {
        *p++ = *s++;
    }
    return p;
}

static char *put_u32(char *p, uint32_t v) {
    char tmp[10];
    uint8_t n = 0;

    do {
        tmp[n++] = (char)('0' + v % 10u);
        v /= 10u;
    } while (v);
    while (n) {
        *p++ = tmp[--n];
    }
    return p;
}

static char *put_i32(char *p, int32_t v) {
    if (v < 0) {
        *p++ = '-';
        v = -v;
    }
    return put_u32(p, (uint32_t)v);
}

static void send_bytes(const void *data, uint16_t len) {
    (void)usb_cdc_write((const uint8_t *)data, len, REMOTE_WRITE_TIMEOUT_MS);
}

static void send_line(char *start, char *end) {
    *end++ = '\n';
    send_bytes(start, (uint16_t)(end - start));
}

static void reply_text(const char *text) {
    char line[96];
    char *p = put_str(line, text);

    send_line(line, p);
}

static void reply_err(const char *why) {
    char line[48];
    char *p = put_str(line, "ERR,");

    p = put_str(p, why);
    send_line(line, p);
}

// --- commands ---------------------------------------------------------------

static void cmd_idn(void) {
    char line[80];
    char *p = put_str(line, "F2C23T,");

    p = put_str(p, REMOTE_FW_TAG);
    p = put_str(p, ",");
    p = put_str(p, HW_TARGET_NAME);
    send_line(line, p);
}

static void cmd_state(void) {
    ui_remote_state_t st;
    char line[48];
    char *p;

    ui_remote_get_state(&st);
    p = put_str(line, "STATE,");
    p = put_u32(p, st.mode);
    p = put_str(p, ",");
    p = put_u32(p, st.overlay);
    p = put_str(p, ",");
    p = put_u32(p, st.dmm_mode);
    p = put_str(p, ",");
    p = put_u32(p, st.scope_display);
    send_line(line, p);
}

static void cmd_dmm(void) {
    ui_remote_state_t st;
    char line[64];
    char *p;

    ui_remote_get_state(&st);
    p = put_str(line, "DMM,");
    p = put_u32(p, st.dmm_mode);
    p = put_str(p, ",");
    p = put_str(p, dmm_value_text());
    p = put_str(p, ",");
    p = put_str(p, dmm_unit_text());
    p = put_str(p, ",");
    p = put_u32(p, dmm_reading_is_real() ? 1u : 0u);
    send_line(line, p);
}

static void cmd_dmm_mode(const char *arg) {
    if (arg[0] < '0' || arg[0] > '9' || arg[1]) {
        reply_err("BAD_ARG");
        return;
    }
    if (ui_remote_set_dmm_mode((uint8_t)(arg[0] - '0'))) {
        reply_text("OK");
    } else {
        reply_err("NOT_IN_DMM");
    }
}

static void cmd_key(const char *arg) {
    for (uint32_t i = 0; i < sizeof(remote_keys) / sizeof(remote_keys[0]); ++i) {
        const char *a = arg;
        const char *b = remote_keys[i].name;

        while (*a && *a == *b) {
            ++a;
            ++b;
        }
        if (!*a && !*b) {
            ui_inject_keys(remote_keys[i].key); // upstream key path (same as its KEY: command)
            reply_text("OK");
            return;
        }
    }
    reply_err("UNKNOWN_KEY");
}

static void cmd_screen(void) {
    const uint16_t *fb = lcd_framebuffer();
    char line[64];
    char *p;
    uint32_t total = (uint32_t)LCD_WIDTH * LCD_HEIGHT * 2u;
    const uint8_t *src = (const uint8_t *)fb;

    if (!fb) {
        reply_err("NO_FRAMEBUFFER");
        return;
    }
    p = put_str(line, "BIN,SCREEN,");
    p = put_u32(p, total);
    p = put_str(p, ",");
    p = put_u32(p, LCD_WIDTH);
    p = put_str(p, ",");
    p = put_u32(p, LCD_HEIGHT);
    p = put_str(p, ",RGB565LE");
    send_line(line, p);
    while (total) {
        uint16_t chunk = total > 512u ? 512u : (uint16_t)total;

        if (!usb_cdc_write(src, chunk, REMOTE_WRITE_TIMEOUT_MS)) {
            return; // host went away or stopped reading
        }
        src += chunk;
        total -= chunk;
    }
    send_bytes("\n", 1);
}

static void cmd_scope(void) {
    char line[128];
    char *p;
    uint16_t count;

    ui_remote_scope_snapshot(&scope_snapshot);
    count = scope_snapshot.count;
    p = put_str(line, "BIN,SCOPE,");
    p = put_u32(p, scope_snapshot.valid ? (uint32_t)count * 2u : 0u);
    p = put_str(p, ",");
    p = put_u32(p, scope_snapshot.valid);
    p = put_str(p, ",");
    p = put_u32(p, scope_snapshot.display);
    p = put_str(p, ",");
    p = put_u32(p, count);
    p = put_str(p, ",");
    p = put_u32(p, scope_snapshot.sample_period_ns);
    p = put_str(p, ",");
    p = put_u32(p, scope_snapshot.frame_id);
    for (uint8_t ch = 0; ch < 2u; ++ch) {
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.enabled[ch]);
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.vdiv_mv[ch]);
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.dc[ch]);
    }
    for (uint8_t ch = 0; ch < 2u; ++ch) {
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.min_raw[ch]);
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.max_raw[ch]);
    }
    send_line(line, p);
    if (scope_snapshot.valid) {
        send_bytes(scope_snapshot.samples[0], count);
        send_bytes(scope_snapshot.samples[1], count);
    }
    send_bytes("\n", 1);
}

static void cmd_diag(void) {
    uint16_t d[USB_CDC_DIAG_COUNT];
    board_timing_t t;
    char line[128];
    char *p = put_str(line, "DIAG");

    usb_cdc_diag(d);
    for (uint8_t i = 0; i < USB_CDC_DIAG_COUNT; ++i) {
        p = put_str(p, ",");
        p = put_u32(p, d[i]);
    }
    // u10: частота ядра (кГц), реальна тривалість delay_ms(1) (мкс), середній (0,1 мс) і
    // найдовший (мс) прохід головного циклу з минулого DIAG?, кількість проходів.
    board_timing_measure(&t);
    p = put_str(p, ",");
    p = put_u32(p, t.cpu_khz);
    p = put_str(p, ",");
    p = put_u32(p, t.delay1_us);
    p = put_str(p, ",");
    p = put_u32(p, t.loop_avg_x10);
    p = put_str(p, ",");
    p = put_u32(p, t.loop_max_ms);
    p = put_str(p, ",");
    p = put_u32(p, t.loops);
    send_line(line, p);
}

static void cmd_cfg_get(void) {
    ui_remote_cfg_t cfg;
    char line[120];
    char *p = put_str(line, "SCOPECFG");

    ui_remote_scope_cfg_get(&cfg);
    for (uint8_t i = 0; i < UI_REMOTE_CFG_FIELDS; ++i) {
        p = put_str(p, ",");
        p = put_i32(p, cfg.v[i]);
    }
    p = put_str(p, ",");
    p = put_u32(p, cfg.running);
    p = put_str(p, ",");
    p = put_u32(p, cfg.timebase_count);
    p = put_str(p, ",");
    p = put_u32(p, cfg.vdiv_count);
    send_line(line, p);
}

static void cmd_cfg_set(const char *arg) {
    int16_t v[UI_REMOTE_CFG_FIELDS];
    uint8_t n = 0;
    uint8_t r;

    while (*arg && n < UI_REMOTE_CFG_FIELDS) {
        int32_t value = 0;
        uint8_t neg = 0;
        uint8_t digits = 0;

        if (*arg == '-') {
            neg = 1;
            ++arg;
        }
        while (*arg >= '0' && *arg <= '9' && value < 100000) {
            value = value * 10 + (*arg++ - '0');
            digits = 1;
        }
        if (!digits || (*arg && *arg != ',')) {
            reply_err("BAD_ARG");
            return;
        }
        v[n++] = (int16_t)(neg ? -value : value);
        if (*arg == ',') {
            ++arg;
        }
    }
    if (n != UI_REMOTE_CFG_FIELDS || *arg) {
        reply_err("BAD_ARG");
        return;
    }
    r = ui_remote_scope_cfg_set(v);
    if (r == 0u) {
        reply_text("OK");
    } else {
        reply_err(r == 1u ? "NOT_IN_SCOPE" : "OUT_OF_RANGE");
    }
}

// --- u10: повний буфер і генератор -----------------------------------------

static uint8_t equals(const char *a, const char *b);

// Надсилає один канал із буфера, де CH1/CH2 лежать почергово, без копії всього буфера.
static uint8_t send_channel(const uint8_t *interleaved, uint16_t count, uint8_t ch) {
    uint8_t chunk[64];

    for (uint16_t i = 0; i < count;) {
        uint8_t n = 0;

        while (n < sizeof(chunk) && i < count) {
            chunk[n++] = interleaved[(uint16_t)(i * 2u + ch)];
            ++i;
        }
        if (!usb_cdc_write(chunk, n, REMOTE_WRITE_TIMEOUT_MS)) {
            return 0;
        }
    }
    return 1;
}

// SCOPE:ALL? - як SCOPE?, але весь буфер захоплення (2048 відліків на канал) і ще три поля:
// початок і довжина видимого вікна та номер відліку тригера.
static void cmd_scope_all(void) {
    char line[160];
    char *p;
    uint16_t count;
    uint16_t view_start;
    uint16_t view_count;
    uint16_t trig;
    const uint8_t *raw;

    ui_remote_scope_snapshot(&scope_snapshot); // поля заголовка й min/max - ті самі, що в SCOPE?
    raw = ui_remote_scope_raw(&count, &view_start, &view_count, &trig);
    if (!raw) {
        count = 0;
    }
    p = put_str(line, "BIN,SCOPEALL,");
    p = put_u32(p, (uint32_t)count * 2u);
    p = put_str(p, ",");
    p = put_u32(p, raw ? 1u : 0u);
    p = put_str(p, ",");
    p = put_u32(p, scope_snapshot.display);
    p = put_str(p, ",");
    p = put_u32(p, count);
    p = put_str(p, ",");
    p = put_u32(p, scope_snapshot.sample_period_ns);
    p = put_str(p, ",");
    p = put_u32(p, scope_snapshot.frame_id);
    for (uint8_t ch = 0; ch < 2u; ++ch) {
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.enabled[ch]);
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.vdiv_mv[ch]);
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.dc[ch]);
    }
    for (uint8_t ch = 0; ch < 2u; ++ch) {
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.min_raw[ch]);
        p = put_str(p, ",");
        p = put_u32(p, scope_snapshot.max_raw[ch]);
    }
    p = put_str(p, ",");
    p = put_u32(p, view_start);
    p = put_str(p, ",");
    p = put_u32(p, view_count);
    p = put_str(p, ",");
    p = put_u32(p, trig);
    send_line(line, p);
    if (raw && (!send_channel(raw, count, 0) || !send_channel(raw, count, 1))) {
        return;
    }
    send_bytes("\n", 1);
}

static void cmd_gen_get(void) {
    ui_remote_gen_t g;
    char line[80];
    char *p = put_str(line, "GEN,");

    ui_remote_gen_get(&g);
    p = put_u32(p, g.running);
    p = put_str(p, ",");
    p = put_u32(p, g.wave);
    p = put_str(p, ",");
    p = put_u32(p, g.freq_hz);
    p = put_str(p, ",");
    p = put_u32(p, g.duty_percent);
    p = put_str(p, ",");
    p = put_u32(p, g.amp_tenths_v);
    p = put_str(p, ",");
    p = put_u32(p, g.wave_count);
    send_line(line, p);
}

// GEN:WAVES? - номери й назви форм, які приймає генератор: WAVES,0=SINE,1=RECT,...
static void cmd_gen_waves(void) {
    char line[320];
    char *p = put_str(line, "WAVES");
    ui_remote_gen_t g;

    ui_remote_gen_get(&g);
    for (uint8_t w = 0; w < g.wave_count; ++w) {
        if (!ui_remote_gen_wave_valid(w)) {
            continue;
        }
        p = put_str(p, ",");
        p = put_u32(p, w);
        p = put_str(p, "=");
        p = put_str(p, ui_remote_gen_wave_name(w));
    }
    send_line(line, p);
}

static uint8_t parse_u32_list(const char *arg, uint32_t *v, uint8_t want) {
    uint8_t n = 0;

    while (*arg && n < want) {
        uint32_t value = 0;
        uint8_t digits = 0;

        while (*arg >= '0' && *arg <= '9' && value < 100000000u) {
            value = value * 10u + (uint32_t)(*arg++ - '0');
            digits = 1;
        }
        if (!digits || (*arg && *arg != ',')) {
            return 0;
        }
        v[n++] = value;
        if (*arg == ',') {
            ++arg;
        }
    }
    return (n == want && !*arg) ? 1u : 0u;
}

static void gen_reply_result(uint8_t r) {
    if (r == 0u) {
        reply_text("OK");
    } else {
        reply_err(r == 1u ? "IN_DMM" : "OUT_OF_RANGE");
    }
}

// GEN <вихід 0|1>,<форма>,<частота Гц>,<шпаруватість %>,<амплітуда 0,1 В>
static void cmd_gen_set(const char *arg) {
    uint32_t v[5];
    ui_remote_gen_t g;

    if (!parse_u32_list(arg, v, 5) || v[1] > 255u || v[3] > 255u || v[4] > 255u) {
        reply_err("BAD_ARG");
        return;
    }
    g.running = (uint8_t)v[0];
    g.wave = (uint8_t)v[1];
    g.freq_hz = v[2];
    g.duty_percent = (uint8_t)v[3];
    g.amp_tenths_v = (uint8_t)v[4];
    gen_reply_result(ui_remote_gen_set(&g));
}

// --- u15: калібрування нуля -------------------------------------------------

// CAL? -> CAL,<зсув CH1 x9>,<зсув CH2 x9>,<крок CH1 x9>,<крок CH2 x9> (значення ЦАП 0..4095)
static void cmd_cal_get(void) {
    uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT];
    uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT];
    char line[200];
    char *p = put_str(line, "CAL");

    ui_remote_cal_get(bias, rate);
    for (uint8_t t = 0; t < 2u; ++t) {
        for (uint8_t ch = 0; ch < 2u; ++ch) {
            for (uint8_t r = 0; r < SETTINGS_SCOPE_RANGE_COUNT; ++r) {
                p = put_str(p, ",");
                p = put_u32(p, t ? rate[ch][r] : bias[ch][r]);
            }
        }
    }
    send_line(line, p);
}

// CAL:SET <36 чисел у тому ж порядку, що й CAL?>
static void cmd_cal_set(const char *arg) {
    uint32_t v[4u * SETTINGS_SCOPE_RANGE_COUNT];
    uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT];
    uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT];
    uint8_t r;

    if (!parse_u32_list(arg, v, (uint8_t)(4u * SETTINGS_SCOPE_RANGE_COUNT))) {
        reply_err("BAD_ARG");
        return;
    }
    for (uint8_t ch = 0; ch < 2u; ++ch) {
        for (uint8_t i = 0; i < SETTINGS_SCOPE_RANGE_COUNT; ++i) {
            uint32_t b = v[ch * SETTINGS_SCOPE_RANGE_COUNT + i];
            uint32_t k = v[(2u + ch) * SETTINGS_SCOPE_RANGE_COUNT + i];
            bias[ch][i] = (uint16_t)(b > 65535u ? 65535u : b);
            rate[ch][i] = (uint16_t)(k > 65535u ? 65535u : k);
        }
    }
    r = ui_remote_cal_set(bias, rate);
    if (r == 0u) {
        reply_text("OK");
    } else {
        reply_err(r == 3u ? "BUSY" : "OUT_OF_RANGE");
    }
}

static void cmd_cal_zero(void) {
    uint8_t r = ui_remote_cal_zero_start();

    if (r == 0u) {
        reply_text("OK");
    } else {
        reply_err(r == 4u ? "NOT_SUPPORTED" : r == 3u ? "BUSY" : "NOT_IN_SCOPE");
    }
}

// CAL:ZERO? -> CALZERO,<стан>,<діапазон>,<канали з помилкою>,<до CH1 x9>,<до CH2 x9>,<після CH1 x9>,<після CH2 x9>
// (середнє в 0,1 відліку від 128)
static void cmd_cal_zero_status(void) {
    ui_remote_cal_status_t st;
    char line[300]; // 36 значень до 7 символів
    char *p = put_str(line, "CALZERO,");

    ui_remote_cal_zero_status(&st);
    p = put_u32(p, st.state);
    p = put_str(p, ",");
    p = put_u32(p, st.range);
    p = put_str(p, ",");
    p = put_u32(p, st.error_mask);
    for (uint8_t t = 0; t < 2u; ++t) {
        for (uint8_t ch = 0; ch < 2u; ++ch) {
            for (uint8_t r = 0; r < SETTINGS_SCOPE_RANGE_COUNT; ++r) {
                p = put_str(p, ",");
                p = put_i32(p, t ? st.after_x10[ch][r] : st.before_x10[ch][r]);
            }
        }
    }
    send_line(line, p);
}

// --- u14: версія і налаштування ---------------------------------------------

static void cmd_ver(void) {
    char line[48];
    char *p = put_str(line, "VER,");

    p = put_str(p, ui_remote_version());
    send_line(line, p);
}

// SETTINGS? -> SETTINGS,<звук>,<екран>,<старт>,<сон>,<USB>,<мова>,<усереднення> (номери значень)
static void cmd_settings(void) {
    uint8_t v[UI_REMOTE_SETTINGS_FIELDS];
    char line[64];
    char *p = put_str(line, "SETTINGS");

    ui_remote_settings(v);
    for (uint8_t i = 0; i < UI_REMOTE_SETTINGS_FIELDS; ++i) {
        p = put_str(p, ",");
        p = put_u32(p, v[i]);
    }
    send_line(line, p);
}

// --- u12: журнал подій приладу ----------------------------------------------
// LOG? -> BIN,LOG,<байтів>,<записів>,<зараз мс>,<загублено>,<місткість> \n + записи + \n.
// Запис - 8 байтів little-endian: мс (u32), тип << 24 | дані (u32). Записи після читання зникають.
static void cmd_log(void) {
    char line[96];
    char *p;
    uint16_t count = dlog_count();
    uint16_t dropped = dlog_take_dropped();
    dlog_entry_t chunk[16];

    p = put_str(line, "BIN,LOG,");
    p = put_u32(p, (uint32_t)count * 8u);
    p = put_str(p, ",");
    p = put_u32(p, count);
    p = put_str(p, ",");
    p = put_u32(p, board_millis());
    p = put_str(p, ",");
    p = put_u32(p, dropped);
    p = put_str(p, ",");
    p = put_u32(p, DLOG_CAPACITY);
    send_line(line, p);
    while (count) {
        uint8_t bytes[16 * 8];
        uint16_t n = dlog_take(chunk, count > 16u ? 16u : count);

        if (!n) {
            break;
        }
        for (uint16_t i = 0; i < n; ++i) {
            for (uint8_t b = 0; b < 4u; ++b) {
                bytes[i * 8u + b] = (uint8_t)(chunk[i].ms >> (8u * b));
                bytes[i * 8u + 4u + b] = (uint8_t)(chunk[i].word >> (8u * b));
            }
        }
        if (!usb_cdc_write(bytes, (uint16_t)(n * 8u), REMOTE_WRITE_TIMEOUT_MS)) {
            return;
        }
        count = (uint16_t)(count - n);
    }
    send_bytes("\n", 1);
}

// --- u10: SCPI-підмножина ---------------------------------------------------
// Команди без "?" нічого не відповідають (як вимагає SCPI); помилку можна прочитати
// :SYST:ERR?. Числа: напруги у вольтах, частота в герцах, час у секундах.

static int16_t scpi_error;              // 0 або код останньої помилки SCPI
static uint8_t scpi_wave_source;        // 0 = CHAN1, 1 = CHAN2

// Одне слово SCPI: коротка форма - великі літери шаблону, довга - увесь шаблон.
static uint8_t scpi_word(const char **p, const char *pattern) {
    const char *s = *p;
    uint8_t len = 0;
    uint8_t short_len = 0;
    uint8_t long_len = 0;

    while (s[len] && s[len] != ':' && s[len] != ' ' && s[len] != '?') {
        ++len;
    }
    while (pattern[long_len]) {
        if (pattern[long_len] >= 'A' && pattern[long_len] <= 'Z') {
            short_len = (uint8_t)(long_len + 1u);
        }
        ++long_len;
    }
    if (len != short_len && len != long_len) {
        return 0;
    }
    for (uint8_t i = 0; i < len; ++i) {
        char c = pattern[i];
        if (c >= 'a' && c <= 'z') {
            c = (char)(c - 'a' + 'A');
        }
        if (s[i] != c) {
            return 0;
        }
    }
    *p = s + len;
    return 1;
}

// Як scpi_word, але слово може закінчуватися номером каналу 1/2 (CHAN1, CHANNEL2).
static uint8_t scpi_word_ch(const char **p, const char *pattern, uint8_t *ch) {
    char word[16];
    const char *s = *p;
    const char *w = word;
    uint8_t n = 0;

    while (s[n] && s[n] != ':' && s[n] != ' ' && s[n] != '?' && n < sizeof(word) - 1u) {
        word[n] = s[n];
        ++n;
    }
    if (n < 2u || (word[n - 1u] != '1' && word[n - 1u] != '2')) {
        return 0;
    }
    *ch = (uint8_t)(word[n - 1u] - '1');
    word[n - 1u] = 0;
    if (!scpi_word(&w, pattern) || *w) {
        return 0;
    }
    *p = s + n;
    return 1;
}

static uint8_t scpi_sep(const char **p) {
    if (**p == ':') {
        ++*p;
        return 1;
    }
    return 0;
}

static void scpi_fail(int16_t code) {
    scpi_error = code;
}

// Число з десятковою крапкою й порядком (1.5, 2E3, 0.25e-1) -> значення x 10^scale (ціле).
static uint8_t scpi_number(const char *s, int8_t scale, int32_t *out) {
    int32_t mant = 0;
    int8_t exp10 = 0;
    uint8_t neg = 0;
    uint8_t digits = 0;
    uint8_t frac = 0;

    while (*s == ' ') {
        ++s;
    }
    if (*s == '-' || *s == '+') {
        neg = (uint8_t)(*s == '-');
        ++s;
    }
    while ((*s >= '0' && *s <= '9') || (*s == '.' && !frac)) {
        if (*s == '.') {
            frac = 1;
        } else if (mant < 100000000) {
            mant = mant * 10 + (*s - '0');
            exp10 = (int8_t)(exp10 - (frac ? 1 : 0));
            digits = 1;
        } else if (!frac) {
            ++exp10; // зайві цілі цифри
        }
        ++s;
    }
    if (!digits) {
        return 0;
    }
    if (*s == 'E') {
        int8_t e = 0;
        uint8_t eneg = 0;

        ++s;
        if (*s == '-' || *s == '+') {
            eneg = (uint8_t)(*s == '-');
            ++s;
        }
        if (*s < '0' || *s > '9') {
            return 0;
        }
        while (*s >= '0' && *s <= '9' && e < 30) {
            e = (int8_t)(e * 10 + (*s++ - '0'));
        }
        exp10 = (int8_t)(exp10 + (eneg ? -e : e));
    }
    while (*s == ' ') {
        ++s;
    }
    if (*s) {
        return 0;
    }
    exp10 = (int8_t)(exp10 + scale);
    while (exp10 > 0) {
        if (mant > 214748364) {
            return 0;
        }
        mant *= 10;
        --exp10;
    }
    while (exp10 < 0) {
        mant /= 10;
        ++exp10;
    }
    *out = neg ? -mant : mant;
    return 1;
}

// value x 10^exp у вигляді "<ціле>E<порядок>" (Python float() і pyvisa це читають).
static char *put_sci(char *p, int32_t value, int8_t exp) {
    p = put_i32(p, value);
    p = put_str(p, "E");
    return put_i32(p, exp);
}

static void reply_sci(int32_t value, int8_t exp) {
    char line[32];
    char *p = put_sci(line, value, exp);

    send_line(line, p);
}

static const char *scpi_arg(const char *p) {
    while (*p == ' ') {
        ++p;
    }
    return p;
}

static void scpi_waveform(const char *p) {
    uint16_t count;
    uint16_t view_start;
    uint16_t view_count;
    uint16_t trig;
    const uint8_t *raw;
    uint8_t ch = 0;

    if (scpi_word(&p, "SOURce")) {
        if (*p == '?') {
            reply_text(scpi_wave_source ? "CHAN2" : "CHAN1");
        } else if (*p == ' ' && (p = scpi_arg(p), scpi_word_ch(&p, "CHANnel", &ch)) && !*p) {
            scpi_wave_source = ch;
        } else {
            scpi_fail(-224);
        }
        return;
    }
    if (scpi_word(&p, "DATA") && *p == '?') {
        char hdr[8];
        char *h = hdr;

        raw = ui_remote_scope_raw(&count, &view_start, &view_count, &trig);
        if (!raw) {
            count = 0;
        }
        // IEEE 488.2: #4NNNN + байти + \n
        h = put_str(h, "#4");
        *h++ = (char)('0' + count / 1000u % 10u);
        *h++ = (char)('0' + count / 100u % 10u);
        *h++ = (char)('0' + count / 10u % 10u);
        *h++ = (char)('0' + count % 10u);
        send_bytes(hdr, (uint16_t)(h - hdr));
        if (raw && !send_channel(raw, count, scpi_wave_source)) {
            return;
        }
        send_bytes("\n", 1);
        return;
    }
    if (scpi_word(&p, "PREamble") && *p == '?') {
        char line[160];
        char *q;
        uint32_t vdiv_mv;

        ui_remote_scope_snapshot(&scope_snapshot);
        raw = ui_remote_scope_raw(&count, &view_start, &view_count, &trig);
        if (!raw) {
            count = 0;
        }
        vdiv_mv = scope_snapshot.vdiv_mv[scpi_wave_source];
        // Як у Rigol: формат(0=BYTE), тип(0), точок, 1, крок часу, початок часу, 0,
        // крок напруги (В на відлік = В/под / 26,5), 0, відлік нуля (128).
        q = put_str(line, "0,0,");
        q = put_u32(q, count);
        q = put_str(q, ",1,");
        q = put_sci(q, (int32_t)scope_snapshot.sample_period_ns, -9);
        q = put_str(q, ",");
        // Початок у 10 нс: trig x період у нс не влазить у 32 біти на повільних розгортках (2048 x 2 мс).
        q = put_sci(q, -(int32_t)((uint32_t)trig * (scope_snapshot.sample_period_ns / 10u) +
                                  (uint32_t)trig * (scope_snapshot.sample_period_ns % 10u) / 10u), -8);
        q = put_str(q, ",0,");
        q = put_sci(q, (int32_t)(vdiv_mv * 37700u / 1000u), -6); // 754/20000 мВ на (мВ/под)
        q = put_str(q, ",0,128");
        send_line(line, q);
        return;
    }
    scpi_fail(-113);
}

static void scpi_measure(const char *p) {
    static const char *const names[] = {"VPP", "VMAX", "VMIN", "VAVerage", "VRMS", "FREQuency"};
    uint8_t what = 0xFFu;
    uint8_t ch = 0;
    uint8_t ok;
    int32_t v;

    for (uint8_t i = 0; i < 6u; ++i) {
        if (scpi_word(&p, names[i])) {
            what = i;
            break;
        }
    }
    if (what == 0xFFu && scpi_word(&p, "VAVG")) {
        what = UI_REMOTE_MEAS_VAVG; // як у Rigol (З10)
    }
    if (what == 0xFFu || *p != '?') {
        scpi_fail(-113);
        return;
    }
    ++p;
    p = scpi_arg(p);
    if (*p && (!scpi_word_ch(&p, "CHANnel", &ch) || *p)) {
        scpi_fail(-224);
        return;
    }
    v = ui_remote_measure(ch, what, &ok);
    if (!ok) {
        reply_text("9.9E37"); // SCPI: немає значення
    } else if (what == UI_REMOTE_MEAS_FREQ) {
        reply_sci(v, 0);
    } else {
        reply_sci(v, -3);
    }
}

static void scpi_channel(uint8_t ch, const char *p) {
    ui_remote_cfg_t cfg;
    int16_t *c;

    ui_remote_scope_cfg_get(&cfg);
    c = &cfg.v[6 + ch * 5];
    if (scpi_word(&p, "SCALe") && *p == '?') {
        ui_remote_scope_snapshot(&scope_snapshot);
        reply_sci((int32_t)scope_snapshot.vdiv_mv[ch], -3);
    } else if (scpi_word(&p, "COUPling") && *p == '?') {
        reply_text(c[3] ? "DC" : "AC");
    } else if (scpi_word(&p, "DISPlay") && *p == '?') {
        reply_text(c[0] ? "1" : "0");
    } else if (scpi_word(&p, "PROBe") && *p == '?') {
        reply_text(c[1] ? "10" : "1");
    } else {
        scpi_fail(-113);
    }
}

static void scpi_source(const char *p) {
    ui_remote_gen_t g;
    int32_t v;
    uint8_t r;

    ui_remote_gen_get(&g);
    if (scpi_word(&p, "FUNCtion")) {
        if (*p == '?') {
            reply_text(ui_remote_gen_wave_name(g.wave));
            return;
        }
        p = scpi_arg(p);
        r = 0xFFu;
        for (uint8_t w = 0; w < g.wave_count; ++w) {
            const char *a = p;
            const char *b = ui_remote_gen_wave_name(w);

            while (*a && *a == *b) {
                ++a;
                ++b;
            }
            if (ui_remote_gen_wave_valid(w) && !*a && !*b) {
                r = w;
            }
        }
        if (r == 0xFFu && scpi_number(p, 0, &v) && v >= 0 && v < g.wave_count) {
            r = (uint8_t)v;
        }
        if (r == 0xFFu) {
            scpi_fail(-224);
            return;
        }
        g.wave = r;
    } else if (scpi_word(&p, "FREQuency")) {
        if (*p == '?') {
            reply_sci((int32_t)g.freq_hz, 0);
            return;
        }
        if (!scpi_number(p, 0, &v) || v < 0) {
            scpi_fail(-224);
            return;
        }
        g.freq_hz = (uint32_t)v;
    } else if (scpi_word(&p, "VOLTage")) {
        if (*p == '?') {
            reply_sci(g.amp_tenths_v, -1);
            return;
        }
        if (!scpi_number(p, 1, &v) || v < 0 || v > 255) {
            scpi_fail(-224);
            return;
        }
        g.amp_tenths_v = (uint8_t)v;
    } else if (scpi_word(&p, "DCYCle")) {
        if (*p == '?') {
            reply_sci(g.duty_percent, 0);
            return;
        }
        if (!scpi_number(p, 0, &v) || v < 0 || v > 255) {
            scpi_fail(-224);
            return;
        }
        g.duty_percent = (uint8_t)v;
    } else {
        scpi_fail(-113);
        return;
    }
    r = ui_remote_gen_set(&g);
    if (r) {
        scpi_fail(r == 1u ? -221 : -222); // -221 конфлікт налаштувань, -222 поза межами
    }
}

static void scpi_output(const char *p) {
    ui_remote_gen_t g;

    ui_remote_gen_get(&g);
    if (*p == '?') {
        reply_text(g.running ? "1" : "0");
        return;
    }
    p = scpi_arg(p);
    if (equals(p, "ON") || equals(p, "1")) {
        g.running = 1;
    } else if (equals(p, "OFF") || equals(p, "0")) {
        g.running = 0;
    } else {
        scpi_fail(-224);
        return;
    }
    if (ui_remote_gen_set(&g)) {
        scpi_fail(-221);
    }
}

static void scpi_execute(const char *p) {
    uint8_t ch;

    scpi_sep(&p);
    if (equals(p, "*OPC?")) {
        reply_text("1");
    } else if (equals(p, "*CLS")) {
        scpi_error = 0;
    } else if (scpi_word(&p, "RUN") && !*p) {
        if (ui_remote_set_running(1, 0)) {
            scpi_fail(-221);
        }
    } else if (scpi_word(&p, "STOP") && !*p) {
        if (ui_remote_set_running(0, 0)) {
            scpi_fail(-221);
        }
    } else if (scpi_word(&p, "SINGle") && !*p) {
        if (ui_remote_set_running(1, 1)) {
            scpi_fail(-221);
        }
    } else if (scpi_word(&p, "WAVeform") && scpi_sep(&p)) {
        scpi_waveform(p);
    } else if (scpi_word(&p, "MEASure") && scpi_sep(&p)) {
        scpi_measure(p);
    } else if (scpi_word_ch(&p, "CHANnel", &ch) && scpi_sep(&p)) {
        scpi_channel(ch, p);
    } else if (scpi_word(&p, "TIMebase") && scpi_sep(&p) && scpi_word(&p, "SCALe") && *p == '?') {
        reply_sci((int32_t)ui_remote_timebase_unit_ns(), -8); // unit = 0.1 div: E-8 gives s/div
    } else if (scpi_word(&p, "SOURce") && scpi_sep(&p)) {
        scpi_source(p);
    } else if (scpi_word(&p, "OUTPut")) {
        scpi_output(p);
    } else if (scpi_word(&p, "DMM") && scpi_sep(&p)) {
        if (scpi_word(&p, "READ") && *p == '?') {
            reply_text(dmm_value_text());
        } else if (scpi_word(&p, "UNIT") && *p == '?') {
            reply_text(dmm_unit_text());
        } else {
            scpi_fail(-113);
        }
    } else if (scpi_word(&p, "SYSTem") && scpi_sep(&p) && scpi_word(&p, "ERRor") && *p == '?') {
        static const struct {
            int16_t code;
            const char *text;
        } texts[] = {
            {0, "0,\"No error\""},
            {-113, "-113,\"Undefined header\""},
            {-221, "-221,\"Settings conflict\""},
            {-222, "-222,\"Data out of range\""},
            {-224, "-224,\"Illegal parameter value\""},
        };
        const char *text = texts[0].text;

        for (uint8_t i = 0; i < sizeof(texts) / sizeof(texts[0]); ++i) {
            if (texts[i].code == scpi_error) {
                text = texts[i].text;
            }
        }
        reply_text(text);
        scpi_error = 0;
    } else {
        scpi_fail(-113);
    }
}

// --- dispatcher -------------------------------------------------------------

static uint8_t starts_with(const char *s, const char *prefix) {
    while (*prefix) {
        if (*s++ != *prefix++) {
            return 0;
        }
    }
    return 1;
}

static uint8_t equals(const char *a, const char *b) {
    while (*a && *a == *b) {
        ++a;
        ++b;
    }
    return (!*a && !*b) ? 1u : 0u;
}

static uint8_t has_colon(const char *s) {
    while (*s) {
        if (*s++ == ':') {
            return 1;
        }
    }
    return 0;
}

// Upstream command prefixes, as handle_cdc_rx_command() in usb_msc.c recognises them.
static uint8_t is_upstream_command(const char *cmd) {
    static const char *const prefixes[] = {"MODE:", "KEY:", "GEN:", "UPD?", "SHOT", "SCOPE:", "BENCH:"};
    if (equals(cmd, "SCOPE:ALL?") || equals(cmd, "GEN:WAVES?")) {
        return 0;
    }
    if (!session && equals(cmd, "VER?")) {
        return 1;
    }
    for (uint8_t i = 0; i < sizeof(prefixes) / sizeof(prefixes[0]); ++i) {
        if (starts_with(cmd, prefixes[i])) {
            return 1;
        }
    }
    return 0;
}

static void execute(char *cmd) {
    if (is_upstream_command(cmd)) { // upstream commands are upper case and case sensitive
        usb_cdc_upstream_command(cmd);
        return;
    }
    for (char *c = cmd; *c; ++c) {
        if (*c >= 'a' && *c <= 'z') {
            *c = (char)(*c - 'a' + 'A');
        }
    }
    if (is_upstream_command(cmd)) {
        usb_cdc_upstream_command(cmd);
        return;
    }
    if (!usb_cdc_connected()) {
        return; // our replies need a host that holds the port open (DTR)
    }
    if (!session) {
        session = 1;
        usb_cdc_set_quiet(1);
    }
    ui_remote_keepalive(); // a connected host counts as user activity (no auto power-off)

    if (equals(cmd, "*IDN?")) {
        cmd_idn();
    } else if (equals(cmd, "STATE?")) {
        cmd_state();
    } else if (equals(cmd, "DMM?")) {
        cmd_dmm();
    } else if (starts_with(cmd, "DMM:MODE ")) {
        cmd_dmm_mode(cmd + 9);
    } else if (starts_with(cmd, "KEY ")) {
        cmd_key(cmd + 4);
    } else if (equals(cmd, "SCREEN?")) {
        cmd_screen();
    } else if (equals(cmd, "SCOPE?")) {
        cmd_scope();
    } else if (equals(cmd, "DIAG?")) {
        cmd_diag();
    } else if (equals(cmd, "SCOPE:ALL?")) {
        cmd_scope_all();
    } else if (equals(cmd, "CAL?")) {
        cmd_cal_get();
    } else if (starts_with(cmd, "CAL:SET ")) {
        cmd_cal_set(cmd + 8);
    } else if (equals(cmd, "CAL:ZERO")) {
        cmd_cal_zero();
    } else if (equals(cmd, "CAL:ZERO?")) {
        cmd_cal_zero_status();
    } else if (equals(cmd, "VER?")) {
        cmd_ver();
    } else if (equals(cmd, "SETTINGS?")) {
        cmd_settings();
    } else if (equals(cmd, "LOG?")) {
        cmd_log();
    } else if (equals(cmd, "GEN?")) {
        cmd_gen_get();
    } else if (equals(cmd, "GEN:WAVES?")) {
        cmd_gen_waves();
    } else if (starts_with(cmd, "GEN ")) {
        cmd_gen_set(cmd + 4);
    } else if (equals(cmd, "SCOPECFG?")) {
        cmd_cfg_get();
    } else if (starts_with(cmd, "SCOPECFG ")) {
        cmd_cfg_set(cmd + 9);
    } else if (cmd[0] == ':' || cmd[0] == '*' || has_colon(cmd)) {
        scpi_execute(cmd); // SCPI: ":MEAS:VPP? CHAN1", "MEAS:VPP?", "*OPC?"
    } else {
        reply_err("UNKNOWN_COMMAND");
    }
}

void remote_poll(void) {
    uint8_t chunk[32];
    uint16_t n;

    usb_cdc_poll();
    if (session && !usb_cdc_connected()) {
        session = 0; // DTR dropped or bus reset: usb_msc.c already unmuted the telemetry
    }
    n = usb_cdc_read(chunk, sizeof(chunk));
    if (n) {
        last_byte_ms = board_millis();
    } else if (cmd_len && !session && board_millis() - last_byte_ms > 100u) {
        // Upstream tools may send a command without a line ending; run what has arrived.
        cmd_buf[cmd_len] = 0;
        execute(cmd_buf);
        cmd_len = 0;
        cmd_overflow = 0;
    }
    for (uint16_t i = 0; i < n; ++i) {
        char c = (char)chunk[i];

        if (c == '\n') {
            if (!cmd_overflow && cmd_len) {
                cmd_buf[cmd_len] = 0;
                execute(cmd_buf);
            } else if (cmd_overflow) {
                reply_err("LINE_TOO_LONG");
            }
            cmd_len = 0;
            cmd_overflow = 0;
        } else if (c != '\r') {
            if (cmd_len < sizeof(cmd_buf) - 1u) {
                cmd_buf[cmd_len++] = c;
            } else {
                cmd_overflow = 1;
            }
        }
    }
}
