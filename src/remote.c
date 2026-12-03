#include "remote.h"

#include "app_config.h"
#include "board.h"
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

#define REMOTE_FW_TAG "OpenScope-USB-1"
#define REMOTE_WRITE_TIMEOUT_MS 1000u

typedef struct {
    const char *name;
    uint32_t key;
} remote_key_t;

static const remote_key_t remote_keys[] = {
    {"MOVE", KEY_MOVE},   {"F2", KEY_F2},       {"F3", KEY_F3},     {"F4", KEY_F4},
    {"AUTO", KEY_AUTO},   {"MENU", KEY_MENU},   {"LEFT", KEY_LEFT}, {"RIGHT", KEY_RIGHT},
    {"UP", KEY_UP},       {"DOWN", KEY_DOWN},   {"OK", KEY_OK},     {"CH1", KEY_CH1},
    {"CH2", KEY_CH2},     {"SAVE", KEY_SAVE},
    {"MOVE_LONG", KEY_MOVE_LONG}, {"F2_LONG", KEY_F2_LONG}, {"F3_LONG", KEY_F3_LONG},
    {"F4_LONG", KEY_F4_LONG},     {"AUTO_LONG", KEY_AUTO_LONG},
    {"SAVE_LONG", KEY_SAVE_LONG}, {"CH1_LONG", KEY_CH1_LONG},
};

static char cmd_buf[128];
static uint8_t cmd_len;
static uint8_t cmd_overflow;
static uint32_t pending_keys;
static ui_remote_scope_t scope_snapshot;

uint32_t remote_take_keys(void) {
    uint32_t keys = pending_keys;
    pending_keys = 0;
    return keys;
}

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
            pending_keys |= remote_keys[i].key;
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
    char line[64];
    char *p = put_str(line, "DIAG");

    usb_cdc_diag(d);
    for (uint8_t i = 0; i < USB_CDC_DIAG_COUNT; ++i) {
        p = put_str(p, ",");
        p = put_u32(p, d[i]);
    }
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

static void execute(char *cmd) {
    for (char *c = cmd; *c; ++c) {
        if (*c >= 'a' && *c <= 'z') {
            *c = (char)(*c - 'a' + 'A');
        }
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
    } else if (equals(cmd, "SCOPECFG?")) {
        cmd_cfg_get();
    } else if (starts_with(cmd, "SCOPECFG ")) {
        cmd_cfg_set(cmd + 9);
    } else {
        reply_err("UNKNOWN_COMMAND");
    }
}

void remote_poll(void) {
    uint8_t chunk[32];
    uint16_t n;

    usb_cdc_poll();
    if (!usb_cdc_connected()) {
        cmd_len = 0;
        cmd_overflow = 0;
        return;
    }
    n = usb_cdc_read(chunk, sizeof(chunk));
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
