#pragma once

#include <stdint.h>

// Line-based remote protocol on the USB virtual COM port. See remote.c and
// docs/USB-PROTOCOL.md for the commands.

// Parses pending bytes from the COM port and runs complete commands. Call it
// often (the main loop calls it every millisecond).
void remote_poll(void);

// Keys injected by the host since the last call, as board.h KEY_* event bits.
// OR the result into the physical key events.
uint32_t remote_take_keys(void);
