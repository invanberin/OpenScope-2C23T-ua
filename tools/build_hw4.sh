#!/bin/bash
# Build OpenScope for FNIRSI 2C23T HW4.0 (app at 0x08007000) with zig cc (clang + lld), no ARM GCC needed.
#   pip install ziglang==0.13.0
# Usage: tools/build_hw4.sh [output.bin]
#   default output: build-zig-hw4/F2C23T-<version from src/ui.c>-HW4.0-08007000.bin
# The source list and its order are fixed so that the same tree always gives the same bytes.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VER="$(sed -n 's/^#define FIRMWARE_VERSION_TEXT "\(.*\)"/\1/p' "$REPO/src/ui.c")"
[ -n "$VER" ] || { echo "FIRMWARE_VERSION_TEXT not found in $REPO/src/ui.c" >&2; exit 1; }
BUILD="$REPO/build-zig-hw4"
OUT="${1:-$BUILD/F2C23T-$VER-HW4.0-08007000.bin}"
BASE=0x08007000
rm -rf "$BUILD"; mkdir -p "$BUILD" "$(dirname "$OUT")"
ZCC="python3 -m ziglang cc"
CFLAGS="-target thumb-freestanding-eabihf -mcpu=cortex_m4+vfp4d16sp -ffreestanding -fno-builtin -fdata-sections -ffunction-sections -fno-unwind-tables -fno-asynchronous-unwind-tables -Os -moutline -Wall -Wextra -I $REPO/src \
 -DAPP_BASE_ADDR=${BASE}u -DAPP_FLASH_SIZE_BYTES=0x00038000u -DFW_STAGE_BASE_ADDR=0x08040000u -DHW_TARGET_HW40=1 \
 -DDMM_UART_BAUD=9600 -DFPGA_SPI_BR=2 -DSCOPE_HW_CAPTURE=1 -DSCOPE_UI_SAFE_STUB=0 -DSCOPE_ANALOG_CONFIG=1 -DSCOPE_ATTENUATOR_CONFIG=1"
# Modules that do not exist yet in older revisions are skipped.
SRCS="startup board display font dmm settings fpga scope siggen fw_update screenshot w25q usb_msc remote i18n debuglog bootloader ui main fft arb_csv fpga_bitstream_hw4"
sed -e "s/ORIGIN = 0x08008000/ORIGIN = $BASE/" -e "s/LENGTH = 224K/LENGTH = 0x00038000/" "$REPO/linker.ld" > "$BUILD/linker.ld"
OBJS=""
for s in $SRCS; do
  [ -f "$REPO/src/$s.c" ] || continue
  $ZCC $CFLAGS -c "$REPO/src/$s.c" -o "$BUILD/$s.o"
  OBJS="$OBJS $BUILD/$s.o"
done
# "cannot find entry symbol _start" is expected: the entry point is the vector table.
$ZCC -target thumb-freestanding-eabihf -mcpu=cortex_m4+vfp4d16sp -nostdlib -Wl,-T,"$BUILD/linker.ld" -Wl,--gc-sections $OBJS -o "$BUILD/out.elf"
python3 "$REPO/tools/elf2bin.py" "$BUILD/out.elf" "$OUT" $BASE
echo "Version: $VER"
ls -l "$OUT"
sha256sum "$OUT"
md5sum "$OUT"
