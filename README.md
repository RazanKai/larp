# larp — 5070-10400F

This is **RazanKai's machine-specific fork** of
[LarpCity/larp](https://github.com/larpcity/larp). It is the branch used to
run and tune the game on one machine, and it tracks both upstream lines:

- **GitHub:** <https://github.com/larpcity/larp>
- **Self-hosted:** <https://git.larpcity.xyz/larpcity/larp>

The upstream README and setup guides live on the upstream `main` branch; this
branch keeps the machine notes and the shared guides in [`docs/`](docs/).

**This repository contains no game files, code, or assets.** You need your own
copy of the game. It is not affiliated with or endorsed by the developer or
publisher.

## This machine

| | |
|---|---|
| GPU | NVIDIA RTX 5070 12 GB (Blackwell) |
| CPU | Intel i5-10400F (6C/12T) |
| RAM | 23 GB |
| OS | CachyOS Linux |
| Runtime | **GE-Proton11-6** (`umu-run`), prefix `umu-ge11` |
| Output | 2560×1440, DLSS Quality (internal 2/3) |
| Cache | btrfs `Gaaaymes/larp-cache` (not the NTFS volume) |

### Why GE-Proton11

Proton 10.0 + vkd3d-proton on this card crashed with `Xid 109`/`Xid 13` in the
dense parts of the world. GE-Proton11-6 has been stable there. This is one
machine, not a general recommendation.

Keep the DLSS/upscaler mode **fixed during a session**. Changing DLSS mode in
play is known to crash the GPU (Xid 13/109) on NVIDIA/Linux within a few
minutes.

## What this branch changes

- `scripts/5070-10400f.sh` — this machine's defaults: 2560×1440, DLSS quality
  at 2/3, a 60 fps requested cap (`LARP_FRAME_RATE=60`, no frame generation),
  the btrfs cache/data paths, and `LARP_STREAM_BUDGET=3000`, injected as
  `--stream-budget 3000` for `run` unless one is passed explicitly.
- 1440p output and the 4K interface patch.
- DLSS quality default of 2/3 (`0.667`).
- Pipeline cache loading: a persistent `blobs-index-v1.txt` beside the blobs,
  and the warm-manifest flush on a warm start (upstream PR #5362). Warm starts
  re-describe the title's pipeline list once per executable, but reuse the
  existing blobs; they do not recreate the pipeline cache.
- External picks of 2026-12-11, each its own commit: stream category budgets
  with `--stream-budget`, the mip lock, a faster refusal by a full texture
  heap, an atomic placement-budget reservation, faster small-mip detile and
  tile, a local-shadow shader fix, streamed textures made off the submit
  thread, and an x86-64-v2 build. Sources, measurements and what was left out
  are in [`docs/5070-10400f-external-picks.md`](docs/5070-10400f-external-picks.md).
- Shared copy slots (`3d35f8e3`): small title-memory and buffer-object copies
  now share slots instead of taking 64 KiB-or-larger buffers each. The copies
  pool fell by 374 MB and the release card-own peak fell from 10,566 MB to
  10,261-10,267 MB, with no frame-rate or stability regression on this machine.
  Measurements and deferred #5697 parts are in the same document.
- Automated cutscene benchmarks (`tools/bench/`): wait for the shader hold,
  press and hold Enter, verify the render-phase start, measure for 275 seconds,
  and emit frame/resource reports. The first matrix and its findings are in
  [`docs/5070-10400f-bench.md`](docs/5070-10400f-bench.md).
- Merged upstream lines, latest first: GitHub `20517945` (which includes
  self-hosted `7ef5a17b`), `cc87ef84`, self-hosted `b0943852` and `b51fbc40`,
  GitHub `0e2680dc`, self-hosted `d9371287` (see
  `git log --first-parent`).

## Run

Use the machine script in place of `larp.exe`, with `umu-run` and the GE11
prefix:

```bash
export WINEPREFIX=/home/nazar/Games/umu/umu-ge11
export PROTONPATH="$HOME/.local/share/Steam/compatibilitytools.d/GE-Proton11-6-x86_64"
export GAMEID=umu-default
export PRESSURE_VESSEL_FILESYSTEMS_RW=/run/media/nazar
export LARP_DLSS_PATH='Z:\run\media\nazar\Gaaaymes\darner-test\nvidia-sdk\Streamline\bin\x64'

scripts/5070-10400f.sh run "Z:\path\to\game.exe" --console series-x --execute
```

The script supplies `LARP_RESOLUTION=2560x1440`, `LARP_UPSCALER=dlss`,
`LARP_UPSCALER_SCALE=0.667`, `LARP_FRAME_RATE=60`, `LARP_CACHE_DIR`,
`LARP_DATA_DIR`, and the 3000 MB stream budget. Override any of them in the
environment, or pass `--stream-budget <MB>` itself.

## Build

Windows MSVC target, cross-compiled from Linux:

```bash
cargo xwin build --release -p larp --target x86_64-pc-windows-msvc
```

The replacement shaders need DXC; point `DXC` at the `dxc` binary and put its
libraries on `LD_LIBRARY_PATH` (see the upstream README on `main`). On this
machine that is `DXC=/var/tmp/scratch/opencode/dxc/bin/dxc` with
`LD_LIBRARY_PATH=/var/tmp/scratch/opencode/dxc/lib`. A build that changes a
replacement shader fails without it. The resulting `larp.exe` needs its
`shader-replace/` folder beside it.

The build targets x86-64-v2 (`.cargo/config.toml`), which this CPU has.

## Cache

- `LARP_CACHE_DIR` points at the btrfs volume, not NTFS.
- `blobs-*` folders are keyed by vkd3d build, shader interface key, and driver
  UUID. Proton changes create a new folder.
- `blobs-index-v1.txt` is a flat name index; a torn or foreign index is healed
  on open, one whole record at a time.
- A new executable invalidates `warm-manifest-v1.bin`, so the first start
  re-describes the list. Blobs are still reused; `created_without_blob` is 0 on
  a warm start. A changed replacement shader creates new blobs for its
  pipelines: the 2026-12-11 local-shadow fix created 4 on the first start,
  none on the second.

## Known limits on this machine

- Moderate scenes (~4–6k draws) run around 26–30 fps with the GPU at 74–96%
  busy. Two complete runs of the 2026-12-11 build had a ~29 fps host median
  at 74–80% busy.
- The densest areas (~11k draws) are GPU-bound at roughly 19–23 fps.
- 12 GB is tight at series-x + 1440p; heavy areas spill into shared memory.
- Stutters in these logs are GPU/streaming or window events, not CPU recording.
  A first use of a pipeline outside the preload list can also cost about a
  second in the driver even when its blob exists (once in two runs).
- `--stream-budget 3000` is the best balance found here; 2500 is safer, 3500
  starts spilling.

## Upstream

- GitHub: <https://github.com/larpcity/larp>
- Self-hosted: <https://git.larpcity.xyz/larpcity/larp>
- Cache-load PR: <https://github.com/larpcity/larp/pull/5362>

## License

GPL-3.0-or-later. See [`LICENSE`](LICENSE). No game files, saves, or assets
belong in this repository.
