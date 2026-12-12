# Automated 5070-10400F runs

`bench.py` runs one fixed route without manual driving:

1. It waits for the layer's `every queued one is made, the title gets its input` line.
2. It finds the new Hyprland window from the launched process tree and focuses it.
3. It sends one 200 ms Enter through `ydotool` (confirm/A; Space did not start this title's menu).
4. It waits for the title's render-phase log line, then measures for 275 seconds from the selected anchor (`--measure-from`, the keypress by default).
5. It closes the window through Hyprland, with a bounded fallback to the process group.
6. It writes the log, run metadata, resource counters and a `frame-report` report.

The script contains no game path, title name or game files. It is specific to
this machine's Hyprland session, `ydotool` daemon and `umu-run` setup.

## Build and stage

Build the Windows executable, then copy it beside its support files:

```bash
cargo xwin build --release -p larp --target x86_64-pc-windows-msvc
python3 tools/bench/bench.py stage \
  --larp-exe target/x86_64-pc-windows-msvc/release/larp.exe \
  --output /run/media/nazar/Gaymes/larp-test/bench-current
```

The support files default to the known-good `exe-ext-20261211` folder and
`target/shader-replace`. Pass `--support-dir` or `--shader-replace` to use
another build's files.

## One run

```bash
python3 tools/bench/bench.py run \
  --name baseline-1 \
  --larp-exe /run/media/nazar/Gaymes/larp-test/bench-current/larp.exe \
  --game /run/media/nazar/Gaaaymes/<game>/<game.exe> \
  --out-dir /run/media/nazar/Gaymes/larp-test/bench-results \
  --stream-budget 3000
```

The defaults are this machine's 1440p DLSS Quality setup, series-x, a 60 fps
request, `LARP_PRELOAD_THREADS=high`, the btrfs cache and the GE-Proton11-6
prefix. `--env KEY=VALUE` adds a tested environment override.
`--card-times` sets `LARP_CARD_TIMES=1`; use that only for attribution, not
for an FPS comparison.

`--measure-from` picks the measurement anchor: `input` (the Enter press, the
default), `render` (the end of the render-phase build), or `gameplay` (the
first frame summary at or above `--gameplay-draws`, default 500). The
gameplay anchor skips the initial low-draw load frames; it does not exclude
cutscenes, which normally exceed the threshold.

The run leaves:

- `<name>.log` — complete layered output;
- `<name>.run.json` — timestamps, command, executable hash and window;
- `<name>.resources.json` — preparation, draw, memory and streaming counters;
- `<name>.frame.json` and `<name>.frame.csv` — the frame-report outputs;
- `<name>.frame-report.json` — frame-report JSON plus its status.

A run is invalid if the marker, window, start key or render-phase acceptance
check fails. Such a run does not produce a frame report; do not compare a
menu-only capture. `--start-key` accepts another Linux input keycode when a
future menu maps differently.

For visual work, `--screenshot-every 1` captures about one frame each second
into `<out-dir>/<name>-shots`. Each file is named with its real elapsed time.
Use those runs for visual comparison, not FPS: full-screen `grim` capture adds
measurable CPU and storage work.

`--video` records only the game region at 30 fps and 50 Mbit/s with NVENC into
`<name>.mp4`; `<name>.video.log` holds its encoder log. This is the better
choice for inspecting short texture pop-in, motion blur and depth-of-field
frames. The recording still adds GPU encoder load, so use normal runs for FPS
comparisons.

The first start of a newly built executable can take many minutes to describe
the title's pipeline list even when every blob is present. The default marker
guard is 20 minutes and prints the remaining queue once a minute. Do not close
inside that preparation window; interrupted warm-ups can make the next start
slower too.

## Sequence

Normal baseline, three runs:

```bash
for n in 1 2 3; do
  python3 tools/bench/bench.py run --name "baseline-$n" ... --stream-budget 3000
done
```

GPU/queue attribution, once:

```bash
python3 tools/bench/bench.py run --name card-times-1 ... --stream-budget 3000 --card-times
```

Then one variable at a time:

```bash
python3 tools/bench/bench.py run --name stream-3200 ... --stream-budget 3200
python3 tools/bench/bench.py run --name mips-640 ... --stream-budget 3000 \
  --env LARP_KEPT_MIPS_MB=640
```

Compare the reports:

```bash
python3 tools/bench/compare.py \
  --out-dir /run/media/nazar/Gaymes/larp-test/bench-results \
  --run baseline-1 --run baseline-2 --run baseline-3 --run stream-3200 \
  --baseline baseline-1 --baseline baseline-2 --baseline baseline-3
```

A change is only interesting beyond the baseline spread, with no increase in
shared-memory peaks, over-target samples, crashes or Xid events.

## Tests

```bash
python3 -m unittest discover -s tools/bench -v
```
