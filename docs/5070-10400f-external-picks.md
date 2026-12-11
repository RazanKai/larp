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
| [VictoryArch](https://git.gtahub.st/VictoryArch/VictoryArch) (`victoryarch-larp122`) | A fork of upstream `3a4c0c78` | The static sampler pin |
| [skuza-oss/vodka](https://github.com/skuza-oss/vodka) | A Windows-only fork with no shared history | Nothing |

Where a fork's commit was a copy of an open upstream PR, the upstream PR's
head was used: it is rebased on current `main` and keeps its author and
tests.

## What was taken

| Commit | Source | What it does | How it was checked |
|---|---|---|---|
| `f468626f` | upstream `main` `cc87ef84` | The memory account is logged while the card is over its budget (upstream #2676); overlay upload pool (#2268) | Merge had no conflicts |
| `25dc0709` | upstream PR #3895 | `--stream-budget` lowered the ten stream category budgets in its ratio, the 1 MB and 8 MB ones to 0.4 and 3.8 MB on this machine. Categories of at most 16 MB now keep the title's budget | Applied unchanged; the commit's test is in the tree |
| `27337753` | upstream PR #4448 | A level's image was read out of write-combined upload memory while the global mip lock was held (326 ms at worst upstream). The lock is released first | Applied unchanged; the commit's test is in the tree |
| `963d2fd1`, `1f90b562`, `ed577f6c` | upstream PR #3700 | The texture allocator walked every free piece of a full heap before refusing a texture. It refuses at once now | Applied with the PR's tests beside this tree's own `texheap` tests. This is the same two-line change as freaky-larp `2bb7820` |
| `ff7ecc5f`, `a13b7fb1`, `2a6535ff` | upstream PR #3515 | Small mip levels are detiled and tiled through the same cache-line strips as whole tiles | 72 `larp-formats` tests pass on this CPU. Measured here with the crate's `detile_bench`: small-mip detile 21–23% faster and tile 21–40% faster, **only with the x86-64-v2 build below**; with the old SSE2 build the change is within noise |
| `4f6746f2` | upstream PR #3958 | Four local-shadow trace replacements lost one denoise record per wave (columns of tiles in soft local shadows). This machine runs `local_shadow_quality=high` | Applied unchanged; the four shaders are rebuilt by DXC |
| `a571c8e1` | freaky-larp `3f3d50f` | A streamed texture's host texture was made on the submit thread. It is made on the detile thread instead | Applied unchanged. The smallest form of an idea that upstream (#2694, #3092, #5698) and VictoryArch (PR #5) each implement at 80–840 lines |
| `a0d519f1`, `9e7c5d78` | VictoryArch `e0d11d3c` | Under Wine on NVIDIA the driver compiles pipelines with static samplers again when it has their blobs, because the order workers first meet the sampler states changes between runs. One never-run pipeline per sampler state is made in a fixed order at start | Applied unchanged apart from its switch reading this tree's `env_bool`. See below |
| `0b4cd5ed` | upstream PR 727 (self-hosted) | Two threads could both take the last of the placement budget | Applied; the PR's test is in the tree |
| `80dbf250` | upstream PR #4015 (its `.cargo/config.toml` change) | Builds for x86-64-v2 instead of SSE2 | See below |

### The static sampler pin (`a0d519f1`)

Five runs in the test logs held the title at start for 167–532 seconds with
every pipeline already having a blob, where runs of the same executable
held for 12–29 seconds. VictoryArch's card test on the same driver version
(620.85.02) attributes that to the sampler order. This is the one pick whose
effect is not yet measured on this machine: it needs complete runs with the
pin on and with `LARP_SAMPLER_PIN=0`, taken along the same route.

- The first start after this update compiles the pipelines with static
  samplers once more. A slow first start is expected, a slow third is not.
- `LARP_SAMPLER_PIN=0` turns it off for one run.

### The x86-64-v2 build (`80dbf250`)

Upstream measured 16% less time decoding audio frames. On this CPU the
texture detile benchmark gains only come with it (see #3515 above), and a
v3 (AVX2) build was no faster than v2 there. The binary now needs SSE4.2 and
POPCNT (any CPU from 2010 on); upstream's startup check for older CPUs is
not in this tree.

## What was left out

| Candidate | Source | Why not |
|---|---|---|
| Keep updatable ray-tracing structures whole (`#4021`); skip the compacted-size query on updates (`#1690`) | upstream PRs, freaky-larp | Fixes for a Wine Xid 13/109. Every device removal in the test logs happened on Proton 10; none of the GE-Proton11-6 runs has. #4021 also gives up compaction of skinned structures, and this card already keeps ~0.5 GB in shared memory. Both need a manual port |
| Keep empty texture heaps mapped (`#595`, `brunofgmag`) | VictoryArch `7803076f`, a branch in this repo | The other Xid 13/109 fix class. About 500 lines of conflict in `cardmem.rs` and `texheap.rs`; the same stability record as above |
| Restore queued upload bytes on a concurrent release (`#3732`) | upstream PR, freaky-larp | Real accounting fix for long streaming sessions; conflicts in `texevents.rs`, needs a port |
| Merge neighbouring DirectStorage reads (`fb5eb13`) | freaky-larp | Fewer read calls, no frame-time change measured by its author; conflicts with this tree's newer reader |
| FxHash across `larp-gpu` | VictoryArch `7a80c556` | A CPU-bound gain (4090 at a 30 fps cap). This machine is GPU-bound: the card is 86–96% busy and the host prepares about 4 ms of a 35 ms frame. 51 files, 6 with conflicts |
| Barrier-free disjoint copy lists | VictoryArch PR #12 (`7cc86836`) | Measured where ~45–50 MB per frame is copied. This machine's logs show 0.3 MB per frame |
| In-play pipeline worker cap | VODKA, upstream PR #3740 | No evidence here: in-play pipelines are made by the title's own thread while it waits |
| `LARP_PRELOAD_THREADS=6` | VODKA | `high` (9 workers) is upstream's measured 12% faster on a cold compile and fits in this machine's memory |
| `LARP_PIPELINE_WAIT_MS=8` with the Wine wait hunk (`22be8a6`) | freaky-larp | Turns a long wait for a new pipeline into a dropped draw: the object is not drawn until the pipeline is made. This tree keeps upstream's waiting |
| BVH box test that keeps grazing rays (`138445dc`) | VictoryArch | A visual fix (black blotches near walls) that re-translates every shader once. Ready on the branch `optional/bvh-grazing-ray`; not seen on this machine |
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
