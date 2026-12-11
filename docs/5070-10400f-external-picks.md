# 5070-10400F: external picks, 2026-12-11

Changes taken from three forks into `5070-10400f`, chosen for this one
machine (GE-Proton11-6, RTX 5070 12 GB, i5-10400F, 23 GB, 2560×1440 DLSS
quality, `--console series-x --stream-budget 3000`). Every pick is its own
commit, so one can be reverted alone (`git revert <sha>`).

Forks reviewed:

| Fork | What it is | Taken |
|---|---|---|
| [larpcity/larp](https://github.com/larpcity/larp) (upstream) | The base | A merge of `main` at `cc87ef84`, and the heads of seven open upstream PRs |
| [freaky-larp](https://gitlab.com/freaky-larp-group/freaky-larp) | A Linux/AMD fork of an older upstream | One 4-line commit; the rest was copies of upstream PRs or AMD/RADV work |
| [VictoryArch](https://git.gtahub.st/VictoryArch/VictoryArch) (`victoryarch-larp122`) | A fork of upstream `3a4c0c78` | Nothing in the default branch; two optional branches |
| [skuza-oss/vodka](https://github.com/skuza-oss/vodka) | A Windows-only fork with no shared history | Nothing |

Where a fork's commit was a copy of an open upstream PR, the upstream PR's
head was used: it is rebased on current `main` and keeps its author and
tests.

## What was taken

| Commit | Source | What it does | How it was checked |
|---|---|---|---|
| `f468626f` | upstream `main` `cc87ef84` | The memory account is logged while the card is over its budget (upstream #2676); overlay upload pool (#2268) | Merge had no conflicts |
| `25dc0709` | upstream PR #3895 | `--stream-budget` lowered the ten stream category budgets in its ratio, the 1 MB and 8 MB ones to 0.4 and 3.8 MB on this machine. Categories of at most 16 MB now keep the title's budget | Applied unchanged; the commit's test is in the tree and passes |
| `27337753` | upstream PR #4448 | A level's image was read out of write-combined upload memory while the global mip lock was held (326 ms at worst upstream). The lock is released first | Applied unchanged; the commit's test is in the tree and passes |
| `963d2fd1`, `1f90b562`, `ed577f6c` | upstream PR #3700 | The texture allocator walked every free piece of a full heap before refusing a texture. It refuses at once now | Applied with the PR's tests beside this tree's own `texheap` tests; all pass against the compiled C++ allocator. This is the same two-line change as freaky-larp `2bb7820` |
| `ff7ecc5f`, `a13b7fb1`, `2a6535ff` | upstream PR #3515 | Small mip levels are detiled and tiled through the same cache-line strips as whole tiles | 72 `larp-formats` tests pass on this CPU. Measured here with the crate's `detile_bench`: see below |
| `4f6746f2` | upstream PR #3958 | Four local-shadow trace replacements lost one denoise record per wave (columns of tiles in soft local shadows). This machine runs `local_shadow_quality=high` | Applied unchanged; only these four shaders differ from the last build after recompiling with DXC |
| `a571c8e1` | freaky-larp `3f3d50f` | A streamed texture's host texture was made on the submit thread. It is made on the detile thread instead | Applied unchanged. The smallest form of an idea that upstream (#2694, #3092, #5698) and VictoryArch (PR #5) each implement at 80–840 lines |
| `62a17247` | upstream PR 727 (self-hosted) | Two threads could both take the last of the placement budget | Applied; the PR's race test is in the tree and passes |
| `36116c74` | upstream PR #4015 (its `.cargo/config.toml` change) | Builds for x86-64-v2 instead of SSE2 | See below |

### The x86-64-v2 build (`36116c74`)

Upstream measured 16% less time decoding audio frames. On this CPU the
texture detile gains only come with it: with the old SSE2 build #3515 is
within noise of the base, with v2 it is 21–23% faster at small-mip detile and
21–40% faster at tile. A v3 (AVX2) build is no faster than v2 here, so v3 was
not taken. The binary needs SSE4.2 and POPCNT (any CPU from 2010 on);
upstream's startup check for older CPUs is not in this tree.

Six cells of `detile_bench` on this CPU (median µs for the tail aggregates):

| code | SSE2 (old) | x86-64-v2 | x86-64-v3 |
|---|---|---|---|
| base | 4.49 / 4.20 | 4.42 / 4.55 | 4.36 / 4.10 |
| PR #3515 | 4.28 / 4.21 | **3.47 / 2.59** | 3.52 / 2.69 |

(detile / tile, `4K BC7 64KB_S mips <=64 wide`; the other tail cases agree.)

## Shared copy slots (`3d35f8e3`)

The baseline memory account put the avoidable cost in title-memory copies,
not in texture heaps. With series-x, 2560×1440, DLSS Quality and a 3000 MB
stream budget, the diagnostic run showed 3,372 taken-buffer copies holding
503.7 MB of card memory for 298.5 MB of title ranges, and 2,664 buffer-object
copies holding 229.0 MB for 72.7 MB of objects. The copies pool was 1,241 MB.

`3d35f8e3` ports the small-copy slot idea from upstream #5697 (`87c3c1fb`,
`c77c9956`) with this tree's copy-queue uploads. Copies of up to 32 KiB take
768-byte-aligned slots in shared 4 MiB buffers; readback copies keep their
own buffers. The slot's base is carried through the copy and used as the
`CopyBufferRegion` destination. The direct mapped-write path (`084ddcdd`) is
not used: the later `9a067673` disables it by default under Wine, and forcing
it would add an unvalidated Proton path. A new chunk is allowed while the
card's use stays under its target, because it replaces many allocations of at
least 64 KiB each.

Diagnostic A/B, same settings:

| measure | before | after | change |
|---|---:|---:|---:|
| copies pool on the card | 1,241 MB | 867 MB | -374 MB |
| taken-buffer copies | 503.7 MB | 307.6 MB | -196.1 MB |
| buffer-object copies | 229.0 MB | 70.6 MB | -158.4 MB |
| card-own peak | 10,449 MB | 10,319 MB | -130 MB |
| card-own at the end | 10,236 MB | 9,746 MB | -490 MB |
| shared peak | 658 MB | 642 MB | -16 MB |

Normal-release A/B, FG off and 60 fps requested:

| measure | control | candidate 1 | candidate 2 |
|---|---:|---:|---:|
| card-own peak | 10,566 MB | 10,261 MB | 10,267 MB |
| shared peak | 546 MB | 786 MB once | 546 MB |
| shared at the end | 546 MB | 546 MB | 546 MB |
| median fps | 32.0 | 32.2 | 31.7 |
| median host prep | 3.4 ms | 3.5 ms | 3.6 ms |
| faults / Xid | 0 | 0 | 0 |

Candidate 1's 786 MB shared sample came during a 180 ms hitch and fell back
to 546 MB; candidate 2 and the diagnostic candidate did not repeat it. Routes
were manually driven, so pressure levels and stream refusals are not a clean
comparison. One diagnostic title-memory check reported a 2 KiB write-combined
title buffer written without a lock; that check hashes title memory, not the
slot buffers, and is unrelated to this change. The `larp-gpu` suite passed
659 tests with 0 failures under GE-Proton11-6.

The other #5697 parts were not taken. `2bfec371` only changes the compaction
trigger and depends on the relocation machinery from `29c6e056`, which is
absent here; the copy-pool reduction removed the case for that larger port.
`29c6e056` and `f2fe922d` also add an elastic stream budget that can raise
demand. `084ddcdd` and `9a067673` are the direct-write path described above.
The 32 MiB block, early-copy and `<10 GiB` gating changes were not justified
by this machine's measurements. PR #2784 was rejected because removing the
kept-mip ceiling can increase cache VRAM; `1febc585`, PR #5238 and #595 are
different heap policies and were not needed after this result.

## The startup question

Five runs held the title at start for 167–532 seconds even though every
pipeline already had a blob, where runs of the same executable held for
12–29 seconds. Those slow runs each followed a run that was closed during
the hold, which is consistent with the cache being left in a poor state by
an interrupted warm-up. Complete runs after them were fast (532 s then 17 s
on the same executable). Two complete runs of this update held for 20 s and
17 s, so the pin was not needed.

The static-sampler pin from VictoryArch (`e0d11d3c`) claims a different
cause: that the order workers first meet sampler states changes the driver's
cache places. Its own two-process card test was run on this machine and
driver, with a fresh driver cache and both creation orders:

| run | pin | order | first pipeline of each shader | other 23 sampler states |
|---|---|---|---|---|
| pinned, fwd / rev | on | both | 7–8 ms | 0.02–0.07 ms |
| un-pinned, fwd / rev | off | both | 7–16 ms | 0.02–0.07 ms |

Changing a sampler state costs nothing extra here, with or without the pin.
The pin would also compile all sampler pipelines once more on the first run.
It was therefore **not** taken: its branch was deleted after the test. If
a slow hold ever follows two *complete* runs, VictoryArch's `e0d11d3c` can be
cherry-picked again, with `LARP_SAMPLER_PIN=0` as its control.

## Verification of this build

- `cargo xwin build --release -p larp --target x86_64-pc-windows-msvc` with
  `DXC=/var/tmp/scratch/opencode/dxc/bin/dxc`: no warnings, exit 0.
- `cargo xwin check --workspace --features diagnostics --all-targets` for the
  MSVC target: exit 0.
- 72 `larp-formats` tests on this CPU (including #3515's new tests), and 655
  `larp-gpu` tests under GE-Proton11-6: all pass, 0 failures.
- Of 158 replacement shader files, only the four local-shadow shaders (and
  their `heap-2097152` copies) differ from the last build you ran; the other
  150 are byte-identical, so nothing else invalidates the shader cache.
- Two complete game runs on this machine with manual driving (`ext-1.log`
  and `ext-2.log` under `/run/media/nazar/Gaymes/larp-test`): startup holds
  20 s and 17 s, `created_without_blob` 4 then 0 (the four are the changed
  local-shadow shaders), in-play pipeline waits 1 then 0, no device removal
  or Xid. Host-side medians ~29 fps with the card 74–80% busy on both runs;
  routes were not identical, so frame times are not an A/B.

## What was left out

| Candidate | Source | Why not |
|---|---|---|
| Static sampler pin (`e0d11d3c`) | VictoryArch | Its premise does not reproduce on this driver (see above). Tested and rejected; branch deleted |
| Keep updatable ray-tracing structures whole (`#4021`); skip the compacted-size query on updates (`#1690`) | upstream PRs, freaky-larp | Fixes for a Wine Xid 13/109. Every device removal in the test logs happened on Proton 10; none of the GE-Proton11-6 runs has. #4021 also gives up compaction of skinned structures, and this card already keeps ~0.5 GB in shared memory. Both need a manual port |
| Keep empty texture heaps mapped (`#595`, `brunofgmag`) | VictoryArch `7803076f`, a branch in this repo | The other Xid 13/109 fix class. About 500 lines of conflict in `cardmem.rs` and `texheap.rs`; the same stability record as above |
| Restore queued upload bytes on a concurrent release (`#3732`) | upstream PR, freaky-larp | Real accounting fix for long streaming sessions; conflicts in `texevents.rs`, needs a port |
| Merge neighbouring DirectStorage reads (`fb5eb13`) | freaky-larp | Fewer read calls, no frame-time change measured by its author; conflicts with this tree's newer reader |
| FxHash across `larp-gpu` | VictoryArch `7a80c556` | A CPU-bound gain (4090 at a 30 fps cap). This machine is GPU-bound: the card is 86–96% busy and the host prepares about 4 ms of a 35 ms frame. 51 files, 6 with conflicts |
| Barrier-free disjoint copy lists | VictoryArch PR #12 (`7cc86836`) | Measured where ~45–50 MB per frame is copied. This machine's logs show 0.3 MB per frame |
| In-play pipeline worker cap | VODKA, upstream PR #3740 | No evidence here: in-play pipelines are made by the title's own thread while it waits |
| `LARP_PRELOAD_THREADS=6` | VODKA | `high` (9 workers) is upstream's measured 12% faster on a cold compile and fits in this machine's memory |
| `LARP_PIPELINE_WAIT_MS=8` with the Wine wait hunk (`22be8a6`) | freaky-larp | Turns a long wait for a new pipeline into a dropped draw: the object is not drawn until the pipeline is made. This tree keeps upstream's waiting |
| BVH box test that keeps grazing rays (`138445dc`) | VictoryArch | A visual fix (black blotches near walls) that re-translates every shader once. Ready on `optional/bvh-grazing-ray` (pushed to origin); not seen on this machine |
| Descriptor read spin restarts (`266562f`), drain condvar (`47cb210`) | freaky-larp | Robustness changes with nothing measured on this machine |
| Larger mip pre-create designs | upstream #2694, #3092, #5698 | Superseded here by the 4-line `3f3d50f` form; they can be revisited with a profile of the submit thread |
| DStorage worker budget, libdeflate, host shaders precompiled, freed-memory quarantine, `vamem`, overlay worker | VictoryArch | Opt-in or unmeasured subsystems of 200–4,000 lines |
| Async compute, `thin.rs`, DLSS-G pacing, compiler throttling, title priority cap, alias overlap limit | VODKA | Windows-only, or regressions reported in VODKA's own issues |
| AMD/RADV fixes, FSR and XeLL frame generation, launcher and AppImage, reverts, DLC licences, game-shader replacements | freaky-larp, VictoryArch | Not for an NVIDIA card under Proton, or not this layer's work |

## Reproducing the measurements

The texture benchmark runs natively on this machine:

```bash
cargo test  --release -p larp-formats
RUSTFLAGS="-C target-cpu=x86-64-v2" cargo test --release -p larp-formats --test detile_bench -- --ignored --nocapture
```
