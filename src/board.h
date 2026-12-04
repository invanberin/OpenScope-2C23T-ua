#pragma once

#include <stdint.h>

enum {
    KEY_MOVE  = 1u << 0,
    KEY_F2    = 1u << 1,
    KEY_F3    = 1u << 2,
    KEY_F4    = 1u << 3,
    KEY_AUTO  = 1u << 4,
    KEY_MENU  = 1u << 5,
    KEY_LEFT  = 1u << 6,
    KEY_RIGHT = 1u << 7,
    // On HW V0.4 (checked with an on-device event log) KEY_UP comes from the physical DOWN key and
    // KEY_DOWN from UP. The UI handlers already treat them this way; new handlers must too.
    KEY_UP    = 1u << 8,   // physical DOWN
    KEY_DOWN  = 1u << 9,   // physical UP
    KEY_OK    = 1u << 10,
    KEY_CH1   = 1u << 11,
    KEY_CH2   = 1u << 12,
    KEY_SAVE  = 1u << 13,
    KEY_MOVE_LONG = 1u << 14,
    KEY_F2_LONG = 1u << 15,
    KEY_F3_LONG = 1u << 16,
    KEY_POWER = 1u << 17,
    KEY_REPEAT = 1u << 18,
    KEY_AUTO_LONG = 1u << 19,
    KEY_SAVE_LONG = 1u << 20,
    KEY_F4_LONG = 1u << 21,
    KEY_CH1_LONG = 1u << 22,
};

#define LCD_RESET_PIN (1u << 6) // PD6, active low

void delay_ms(uint32_t ms);
void gpio_config_mask(uint32_t base, uint16_t mask, uint8_t cfg);
void load_counter_init(void);
uint32_t load_counter_read(void);
uint32_t load_counter_elapsed(uint32_t start, uint32_t end);

// OpenScope-2C23T-ua: real time against USB SOF frames (the host sends one per ms while connected).
// Call board_loop_mark() at the start of every main-loop pass.
typedef struct {
    uint32_t cpu_khz;      // core clock measured with SysTick over 8 SOF frames (0 - no SOF)
    uint32_t delay1_us;    // real duration of delay_ms(1), us
    uint16_t loop_avg_x10; // average main-loop pass since the last request, 0.1 ms
    uint16_t loop_max_ms;  // longest pass, ms
    uint32_t loops;        // passes counted
} board_timing_t;

void board_loop_mark(void);
void board_timing_measure(board_timing_t *out); // blocks ~15 ms; resets the loop statistics
// DWT for short active intervals; TMR2 for elapsed time across shallow sleep.
uint32_t board_cycle_counter_read(void);
uint32_t board_wall_cycles(void);
void board_idle_wait(void);
// Main context only; includes time spent rendering and servicing USB.
uint32_t board_millis(void);

void board_init(void);
void power_key_exti_init(void);
void power_key_irq_handler(void);
uint8_t board_power_off_requested(void);
void board_power_off(void);
void board_reboot(void);
void board_backlight_set(uint8_t on);
void board_backlight_set_level(uint8_t percent);
void board_buzzer_init(void);
void board_buzzer_set(uint8_t on);
void board_buzzer_set_full(uint8_t on);
void board_buzzer_set_percent(uint8_t on, uint8_t percent);
void board_buzzer_set_volume(uint8_t percent);
uint8_t board_dmm_beep_active(void);
uint8_t board_dmm_beep_edge_seen(void);
uint32_t board_dmm_beep_edges(void);    // count of DMM IC beep-output edges (PC9 on HW V0.4)
uint32_t board_dmm_beep_last_ms(void);  // board_millis() of the last edge
void board_dmm_beep_irq_arm(uint8_t enabled);
void board_dmm_beep_irq_force_full(uint8_t enabled);
void battery_init(void);
void battery_update(void);
void battery_update_charging_status(void);
uint16_t battery_millivolts(void);
// Battery voltage measured against the internal 1.2 V reference, and VDDA.
uint16_t battery_reference_millivolts(void);
uint16_t battery_vdda_millivolts(void);
uint8_t battery_percent(void);
uint8_t battery_is_charging(void);

void input_init(void);
uint32_t input_read_keys(void);
uint32_t input_take_event(void);
uint8_t input_event_pending(void);
