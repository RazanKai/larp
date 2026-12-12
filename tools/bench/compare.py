#!/usr/bin/env python3
"""Print one table for a set of benchmark runs.

Each run is a name passed after `--run`, resolved beside this tool's output
directory only if a path is not given. The frame report is authoritative for
FPS and frame-time percentiles; the resource report supplies preparation,
draws, memory and streaming counters.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any


def load_run(value: str, out_dir: Path) -> dict[str, Any]:
    path = Path(value)
    if not path.is_absolute() and not path.exists():
        path = out_dir / value
    frame_path = path.with_name(path.name + ".frame-report.json")
    resource_path = path.with_name(path.name + ".resources.json")
    if not frame_path.exists():
        raise SystemExit(f"missing frame report: {frame_path}")
    frame = json.loads(frame_path.read_text())
    resources = json.loads(resource_path.read_text()) if resource_path.exists() else {}
    return {"name": path.name, "frame": frame, "resources": resources}


def number(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def summary(runs: list[dict[str, Any]]) -> list[str]:
    header = [
        "run",
        "fps",
        "p95_ms",
        "change_p95",
        "worst_ms",
        "prep_med",
        "prep_max",
        "draws_med",
        "draws_max",
        "gpu_med",
        "vram_peak",
        "shared_peak",
        "over",
        "drops",
        "drop_MB",
        "refusals",
        "pressure",
        "errors",
    ]
    rows = ["\t".join(header)]
    for run in runs:
        frame = run["frame"]
        resource = run["resources"]
        row = [
            run["name"],
            frame.get("fps"),
            frame.get("median_window_p95"),
            frame.get("median_window_interval_change_p95_ms"),
            frame.get("worst"),
            frame.get("prep"),
            resource.get("prep_ms_max"),
            frame.get("draws"),
            resource.get("draws_max"),
            resource.get("gpu_busy_median"),
            frame.get("peak_vram_used_mb"),
            frame.get("peak_shared_used_mb"),
            f"{resource.get('looks_over_target')}/{resource.get('looks_total')}"
            if resource.get("looks_total") is not None
            else None,
            resource.get("kept_mips_dropped"),
            resource.get("kept_mips_dropped_mb"),
            resource.get("stream_refusals_last_line"),
            resource.get("pressure_level_max"),
            resource.get("errors"),
        ]
        rows.append("\t".join(number(value) for value in row))
    return rows


def noise(runs: list[dict[str, Any]]) -> str:
    fps = [run["frame"]["fps"] for run in runs if run["frame"].get("fps") is not None]
    p95 = [
        run["frame"]["median_window_p95"]
        for run in runs
        if run["frame"].get("median_window_p95") is not None
    ]
    if not fps:
        return "baseline: no FPS values"
    parts = [f"baseline FPS median {statistics.median(fps):.2f}, range {min(fps):.2f}-{max(fps):.2f}"]
    if p95:
        parts.append(f"median-window p95 median {statistics.median(p95):.2f} ms, range {min(p95):.2f}-{max(p95):.2f}")
    return "; ".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--run", action="append", required=True, help="run name or full stem")
    parser.add_argument("--baseline", action="append", default=[], help="run names used for the noise summary")
    args = parser.parse_args()
    runs = [load_run(name, args.out_dir) for name in args.run]
    print("\n".join(summary(runs)))
    baseline = [run for run in runs if run["name"] in set(args.baseline)]
    if baseline:
        print()
        print(noise(baseline))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
