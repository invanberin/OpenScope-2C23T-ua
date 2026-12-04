#!/bin/bash
# Build the HW4.0 image (app at 0x08007000) with zig cc 0.13.0 instead of clang + rust-lld.
# Mirrors `make release-hw4`: same sources (read from the Makefile), defines, memory layout and FPGA packing.
#   pip install ziglang==0.13.0
# Usage: tools/build_hw4.sh [output.bin]
#   default output: build-zig-hw4/F2C23T-<VERSION from Makefile>-HW4.0-08007000.bin
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD="$REPO/build-zig-hw4"
VER="$(sed -n 's/^VERSION ?= //p' "$REPO/Makefile")"
OUT="${1:-$BUILD/F2C23T-$VER-HW4.0-08007000.bin}"
rm -rf "$BUILD"; mkdir -p "$BUILD" "$(dirname "$OUT")"
BASE=0x08007000; SIZE=0x00079000; STAGE=0x08080000
TGT="thumb-freestanding-eabi"   # float ABI softfp with the FPU enabled, as -mfloat-abi=softfp in the Makefile
ZCC="python3 -m ziglang cc"
CFLAGS="-target $TGT -mcpu=cortex_m4+vfp4d16sp -ffreestanding -fno-builtin -fdata-sections -ffunction-sections -fno-unwind-tables -fno-asynchronous-unwind-tables -Os -Wall -Wextra -Werror -I $REPO/src \
 -DAPP_BASE_ADDR=${BASE}u -DAPP_FLASH_SIZE_BYTES=${SIZE}u -DFW_STAGE_BASE_ADDR=${STAGE}u -DHW_TARGET_HW40=1 \
 -DDMM_UART_BAUD=9600 -DFPGA_SPI_BR=2 -DSCOPE_HW_CAPTURE=1 -DSCOPE_UI_SAFE_STUB=0 -DSCOPE_ANALOG_CONFIG=1 -DSCOPE_ATTENUATOR_CONFIG=1 -DFIRMWARE_VERSION_TEXT=\"$VER\""
SRCS=$(sed -n 's/^SRCS := //p' "$REPO/Makefile"); SRCS="$SRCS $(sed -n 's/^SRCS += //p' "$REPO/Makefile")"
sed -e "s/ORIGIN = 0x08008000/ORIGIN = $BASE/" -e "s/LENGTH = 224K/LENGTH = $SIZE/" "$REPO/linker.ld" > "$BUILD/linker.ld"
python3 "$REPO/tools/fpga/pack.py" "$REPO/src/fpga_bitstream_hw4.c" "$BUILD/fpga_packed.c"
OBJS=""
for s in $SRCS; do o="$BUILD/$(basename "$s" .c).o"; $ZCC $CFLAGS -c "$REPO/$s" -o "$o"; OBJS="$OBJS $o"; done
$ZCC $CFLAGS -c "$BUILD/fpga_packed.c" -o "$BUILD/fpga_packed.o"; OBJS="$OBJS $BUILD/fpga_packed.o"
# "cannot find entry symbol _start" is expected: the entry point is the vector table.
$ZCC -target $TGT -mcpu=cortex_m4+vfp4d16sp -nostdlib -Wl,-T,"$BUILD/linker.ld" -Wl,--gc-sections $OBJS -o "$BUILD/out.elf"
python3 "$REPO/tools/elf2bin.py" "$BUILD/out.elf" "$OUT" $BASE
python3 "$REPO/tools/check_layout.py" "$OUT" $BASE $SIZE $STAGE
echo "Version: $VER"; ls -l "$OUT"; sha256sum "$OUT"; md5sum "$OUT"
