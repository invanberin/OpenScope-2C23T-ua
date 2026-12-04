#pragma once

#include <stdint.h>

// Line-based remote protocol on the USB virtual COM port. See remote.c and
// docs/USB-PROTOCOL.md for the commands.

// Parses pending bytes from the COM port and runs complete commands. Call it
// often (the main loop calls it every millisecond).
void remote_poll(void);

// Keys from the host (KEY ...) go straight to ui_inject_keys(), like upstream's KEY: command.
