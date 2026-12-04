#pragma once

#include <stdint.h>

// Virtual COM port (CDC-ACM) that lives next to the mass-storage interface.
// The USB core itself is in usb_msc.c; this is the byte-stream API on top.

// 1 while the host has enumerated the device and a program holds the COM port
// open (DTR asserted). Writes are dropped and reads return nothing otherwise.
uint8_t usb_cdc_connected(void);

// Copies up to max received bytes into dst, returns how many were copied.
uint16_t usb_cdc_read(uint8_t *dst, uint16_t max);

// Queues len bytes for the host. Blocks (up to timeout_ms with no progress)
// while the transmit ring is full. Returns 1 if everything was queued.
uint8_t usb_cdc_write(const uint8_t *src, uint16_t len, uint16_t timeout_ms);

// Re-arms the receive endpoint after the ring was drained. Call from the main loop.
void usb_cdc_poll(void);

// Event counters for diagnosing link problems (wrap at 65535):
//  0 bus resets, 1 DTR dropped, 2 DTR raised, 3 suspend, 4 wakeup, 5 write timeouts,
//  6 writes dropped (not configured), 7 receive overflows, 8 USB error flags (ERR/PMAOVR)
#define USB_CDC_DIAG_COUNT 9
void usb_cdc_diag(uint16_t out[USB_CDC_DIAG_COUNT]);

// OpenScope-2C23T-ua on current upstream: the same port also carries upstream's own commands and
// telemetry. While a line-protocol session is open (set by remote.c) usb_cdc_send_bytes() - the
// upstream telemetry/reply path - stays silent, so binary replies are not interleaved. Dropping DTR
// or a bus reset ends the session.
void usb_cdc_set_quiet(uint8_t quiet);
// Runs one upstream CDC command line (MODE:..., KEY:..., GEN:..., VER?, SHOT, SCOPE:...).
void usb_cdc_upstream_command(const char *line);
