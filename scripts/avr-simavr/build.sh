#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
destination=${1:-"$HOME/.nodalab/bin/nodalab-avr-sim"}
mkdir -p "$(dirname -- "$destination")"
if [ -n "${SIMAVR_INCLUDE:-}" ] || [ -n "${SIMAVR_LIBRARY:-}" ]; then
    : "${SIMAVR_INCLUDE:?Set the simavr include directory}"
    : "${SIMAVR_LIBRARY:?Set the full path to libsimavr}"
    "${CC:-cc}" -std=c11 -O2 -Wall -Wextra -I "$SIMAVR_INCLUDE" \
        "$here/nodalab-avr-sim.c" -o "$destination" "$SIMAVR_LIBRARY"
else
    # pkg-config returns multiple compiler/linker flags.
    ${CC:-cc} -std=c11 -O2 -Wall -Wextra $(pkg-config --cflags simavr) \
        "$here/nodalab-avr-sim.c" -o "$destination" $(pkg-config --libs simavr)
fi
printf '%s\n' "$destination"
