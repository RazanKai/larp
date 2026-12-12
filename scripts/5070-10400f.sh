#!/usr/bin/env bash
# 5070-10400f: RTX 5070 12 GB + i5-10400F, 2560x1440 output, DLSS quality.
#
# Put this beside larp.exe (or source it) and run it in place of the exe.
# The layer's own defaults are untouched: everything here is this machine's.
set -eu
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

# Native 1440p output; DLSS from 1712x960 (quality, 2/3 of the output).
: "${LARP_RESOLUTION:=2560x1440}"
: "${LARP_UPSCALER:=dlss}"
: "${LARP_UPSCALER_SCALE:=0.667}"

# The DLSS model folder: the folder holding nvngx_dlss.dll (for example the
# Streamline 2.14.16 bin\x64). `_nvngx.dll` comes from the NVIDIA Wine driver.
: "${LARP_DLSS_PATH:=}"

# Pipeline cache and saves on the fast btrfs volume beside the game, not the
# NTFS one: one blob per host pipeline is read at every start.
: "${LARP_CACHE_DIR:=/run/media/nazar/Gaaaymes/larp-cache}"
: "${LARP_DATA_DIR:=/run/media/nazar/Gaaaymes/larp-test/data}"

# Preloading: run once with LARP_PRELOAD=1 so the listed pipelines are made,
# saved and flushed (LARP_PRELOAD_FLUSH_S, default 10 s), then run normally.
: "${LARP_PRELOAD_THREADS:=high}"

# The title asks for 30 fps by default. Ask for 60: measured here this
# removes the 30 fps cadence's wasted time (a 16.667 ms frame interval),
# with no visual change. Frame generation stays off; if it is enabled for a
# test, this cap is also what kept its presented-frame p99 near 50 ms
# instead of ~80 ms. Override with LARP_FRAME_RATE in the environment.
: "${LARP_FRAME_RATE:=60}"

# Streamed-texture pool: 3000 MB is the best fit for this card (2500 is
# safer, 3500 starts spilling). Override with --stream-budget or
# LARP_STREAM_BUDGET.
: "${LARP_STREAM_BUDGET:=3000}"

export LARP_RESOLUTION LARP_UPSCALER LARP_UPSCALER_SCALE LARP_DLSS_PATH \
       LARP_CACHE_DIR LARP_DATA_DIR LARP_PRELOAD_THREADS LARP_FRAME_RATE \
       LARP_STREAM_BUDGET

# Make the stream budget this machine's default for `run`, unless the
# caller already passed one. Insert before a trailing `--` (title args).
if [ "${1:-}" = "run" ]; then
    has_budget=0
    for arg in "$@"; do
        case "$arg" in
            --stream-budget|--stream-budget=*) has_budget=1 ;;
        esac
    done
    if [ "$has_budget" = 0 ]; then
        args=()
        inserted=0
        for arg in "$@"; do
            if [ "$arg" = "--" ] && [ "$inserted" = 0 ]; then
                args+=(--stream-budget "$LARP_STREAM_BUDGET")
                inserted=1
            fi
            args+=("$arg")
        done
        if [ "$inserted" = 0 ]; then
            args+=(--stream-budget "$LARP_STREAM_BUDGET")
        fi
        set -- "${args[@]}"
    fi
fi

exec "$here/larp.exe" "$@"
