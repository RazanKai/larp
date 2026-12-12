#!/usr/bin/env python3
"""Run one repeatable 5070-10400F game benchmark.

The runner waits for the layer's "every queued one is made" marker, focuses
the game's Hyprland window, presses Space exactly once, measures for a fixed
duration, and closes the window gracefully. It then writes a frame report and
a small resource/streaming summary beside the log.

This tool is intentionally machine-specific (Hyprland, ydotool and umu-run).
It does not contain a game path or any game files.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TIMESTAMP = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)\s"
)
INPUT_READY = "pipelines: every queued one is made, the title gets its input"
START_ACCEPTED = "pipelines: the title's render phases are built"
WINDOW_CLOSED = "title: constraining then suspending (window closed)"
FRAME_LINE = re.compile(
    r"(?P<fps>\d+(?:\.\d+)?) fps, (?P<ms>\d+(?:\.\d+)?) ms/frame "
    r"\((?P<prep>\d+(?:\.\d+)?) ms preparing:.*?\), "
    r"(?P<draws>\d+) draws/frame;.*?the card about (?P<gpu>\d+)% busy"
)
FRAME_SUMMARY = re.compile(
    r"times between presents over (?P<frames>\d+) frames: shortest "
    r"(?P<shortest>\d+(?:\.\d+)?) ms, median (?P<median>\d+(?:\.\d+)?), "
    r"95th percentile (?P<p95>\d+(?:\.\d+)?), 99th (?P<p99>\d+(?:\.\d+)?), "
    r"longest (?P<longest>\d+(?:\.\d+)?); change from one to the next: "
    r"median (?P<change_median>\d+(?:\.\d+)?) ms, 95th percentile "
    r"(?P<change_p95>\d+(?:\.\d+)?), largest (?P<change_max>\d+(?:\.\d+)?)"
)
CARD_MEMORY = re.compile(
    r"card memory, the system's count: the card's own in use "
    r"(?P<used>\d+) MB of a budget of (?P<budget>\d+) MB, "
    r"the PC's shared with the card in use (?P<shared>\d+) MB of "
    r"(?P<shared_budget>\d+) MB"
)
KEPT_MEMORY = re.compile(r"kept mip textures (?P<kept>\d+)")
HOST_ACCOUNT = re.compile(
    r"on the card (?P<used>\d+):.*?free in the layer's heaps there "
    r"(?P<free>\d+).*?the card's budget: target (?P<target>\d+) of a budget of "
    r"(?P<budget>\d+).*?by class: cache (?P<cache>\d+), placeable "
    r"(?P<placeable>\d+), the title's streaming (?P<streaming>\d+), required "
    r"(?P<required>\d+)"
)
DROP_LINE = re.compile(
    r"since the last line: (?P<over>\d+) of (?P<looks>\d+) looks over the "
    r"target, (?P<dropped>\d+) kept textures dropped for it "
    r"\((?P<dropped_mb>\d+(?:\.\d+)?) MB\)"
)
STREAM_LINE = re.compile(
    r"streamed memory: (?P<refused>\d+) refusals of "
    r"(?P<refused_mb>\d+(?:\.\d+)?) MB in all for the title's budget and "
    r"(?P<room_refused>\d+) of (?P<room_mb>\d+(?:\.\d+)?) MB for room in the "
    r"arena(?: since the start| in the last (?P<period>\d+) s)? "
    r"\(in use (?P<used>\d+(?:\.\d+)?) MB of a (?P<budget>\d+(?:\.\d+)?) MB budget"
)
PRESSURE = re.compile(
    r"streaming pressure: far streamed textures thinned to level "
    r"(?P<level>\d+) of"
)


class BenchError(RuntimeError):
    pass


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_ts(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def strip_ansi(line: str) -> str:
    return ANSI.sub("", line)


def line_timestamp(line: str) -> dt.datetime | None:
    match = TIMESTAMP.match(line)
    return parse_ts(match.group("ts")) if match else None


def to_windows_path(path: str) -> str:
    """Map a Wine/Proton path under the standard `Z:` drive."""
    if re.match(r"^[A-Za-z]:[\\/]", path):
        return path.replace("/", "\\")
    resolved = str(Path(path).expanduser().resolve())
    return "Z:" + resolved.replace("/", "\\")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def command_output(command: list[str]) -> str:
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        raise BenchError(
            f"{' '.join(command)} failed ({result.returncode}): "
            f"{(result.stderr or result.stdout).strip()}"
        )
    return result.stdout


def hypr_repl(expression: str) -> str:
    """Evaluate one Hyprland Lua expression through its IPC."""
    return command_output(["hyprctl", "repl", f"return {expression}"]).strip()


def hypr_window(address: str) -> str:
    if not re.fullmatch(r"0x[0-9a-fA-F]+", address):
        raise BenchError(f"invalid Hyprland window address: {address!r}")
    return f"hl.get_window('address:{address}')"


def hypr_clients() -> list[dict[str, Any]]:
    raw = command_output(["hyprctl", "clients", "-j"])
    try:
        clients = json.loads(raw)
    except json.JSONDecodeError as error:
        raise BenchError(f"hyprctl returned invalid JSON: {error}") from error
    if not isinstance(clients, list):
        raise BenchError("hyprctl clients did not return a list")
    return clients


def focus_window(address: str) -> None:
    """Focus one window and verify that Hyprland made it active."""
    window = hypr_window(address)
    hypr_repl(f"hl.dispatch(hl.dsp.focus({{ window = {window} }}))")
    raw = command_output(["hyprctl", "activewindow", "-j"])
    active = json.loads(raw)
    if active.get("address") != address:
        time.sleep(0.25)
        hypr_repl(f"hl.dispatch(hl.dsp.focus({{ window = {window} }}))")
        active = json.loads(command_output(["hyprctl", "activewindow", "-j"]))
    if active.get("address") != address:
        raise BenchError(
            f"could not focus game window {address}; active is {active.get('address')!r}"
        )


def press_key(code: int, hold_ms: float) -> None:
    """Press and release a Linux input keycode, holding it across game polls."""
    command_output(["ydotool", "key", f"{code}:1"])
    time.sleep(max(0.05, hold_ms / 1000))
    command_output(["ydotool", "key", f"{code}:0"])


def screenshot(folder: Path | None, name: str) -> None:
    """Save the current output for diagnosing a failed start, if asked."""
    if folder is None:
        return
    folder.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["grim", str(folder / f"{name}.png")], text=True, capture_output=True, check=False
    )
    if result.returncode != 0:
        print(f"[bench] screenshot failed: {result.stderr.strip()}", flush=True)


def capture_periodically(
    folder: Path, prefix: str, every: float, stop: threading.Event
) -> None:
    """Capture at roughly `every` seconds, naming each by real elapsed time."""
    started = time.monotonic()
    while not stop.is_set():
        elapsed = time.monotonic() - started
        screenshot(folder, f"{prefix}-t{elapsed:07.1f}s")
        remaining = every - (time.monotonic() - started - elapsed)
        stop.wait(max(0.05, remaining))


def start_video(path: Path, window: dict[str, Any], log_path: Path) -> subprocess.Popen[Any]:
    """Record the game region at high quality with the GPU encoder."""
    if not shutil.which("wf-recorder"):
        raise BenchError("--video needs wf-recorder in PATH")
    at = window.get("at") or [0, 0]
    size = window.get("size") or [0, 0]
    geometry = f"{int(at[0])},{int(at[1])} {int(size[0])}x{int(size[1])}"
    command = [
        "wf-recorder",
        "-c",
        "h264_nvenc",
        "-r",
        "30",
        "-g",
        geometry,
        "-p",
        "preset=p4",
        "-p",
        "tune=hq",
        "-p",
        "rc=cbr",
        "-p",
        "b=50M",
        "-p",
        "maxrate=50M",
        "-p",
        "bufsize=100M",
        "-f",
        str(path),
        "-y",
    ]
    log = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        command,
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    log.close()
    return process


def stop_video(process: subprocess.Popen[Any] | None) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=30)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def descendants(pid: int) -> set[int]:
    """All live descendants of `pid`, from /proc."""
    children: dict[int, list[int]] = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return set()
    for entry in entries:
        if not entry.isdigit():
            continue
        child = int(entry)
        try:
            stat = Path(f"/proc/{child}/stat").read_text()
        except OSError:
            continue
        # The command name is parenthesised and may contain spaces.
        fields = stat.rsplit(")", 1)[-1].split()
        if len(fields) < 2:
            continue
        parent = int(fields[1])
        children.setdefault(parent, []).append(child)
    found: set[int] = set()
    pending = [pid]
    while pending:
        current = pending.pop()
        for child in children.get(current, []):
            if child not in found:
                found.add(child)
                pending.append(child)
    return found


def game_window(before: set[str], launched_pid: int) -> dict[str, Any]:
    """The largest new input-capable window from the launched process tree."""
    tree = {launched_pid, *descendants(launched_pid)}
    candidates = []
    for client in hypr_clients():
        address = client.get("address")
        if not address or address in before:
            continue
        if not (client.get("mapped") and client.get("acceptsInput")):
            continue
        size = client.get("size") or [0, 0]
        area = int(size[0]) * int(size[1])
        if area < 640 * 480:
            continue
        candidates.append((client.get("pid") in tree, bool(client.get("visible")), area, client))
    if not candidates:
        raise BenchError(
            "no new input-capable Hyprland window appeared; refusing to send Space "
            "to an unknown window"
        )
    candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return candidates[0][3]


def wait_for_marker(log_path: Path, process: subprocess.Popen[Any], timeout: float) -> tuple[dt.datetime, dict[str, Any]]:
    deadline = time.monotonic() + timeout
    offset = 0
    pending = b""
    next_progress = time.monotonic() + 60
    last_frame = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise BenchError(f"game exited before the input-ready marker (code {process.returncode})")
        with log_path.open("rb") as source:
            source.seek(offset)
            chunk = source.read()
            end = source.tell()
        data = pending + chunk
        lines = data.split(b"\n")
        pending = lines.pop()
        # Leave an unterminated line in memory: a tracing write may be split
        # across two reads even though the final output is one line.
        offset = end
        for raw in lines:
            line = strip_ansi(raw.decode("utf-8", errors="replace"))
            if INPUT_READY in line:
                stamp = line_timestamp(line)
                if stamp is None:
                    raise BenchError("input-ready marker had no timestamp")
                return stamp, {"marker_line": line}
            if "being made)" in line and "fps," in line:
                last_frame = line[line.find("fps,") - 8 :].strip()
        now = time.monotonic()
        if now >= next_progress:
            if last_frame:
                print(f"[bench] still preparing: {last_frame}", flush=True)
            else:
                print("[bench] still preparing the first shader queue", flush=True)
            next_progress = now + 60
        time.sleep(0.25)
    suffix = f"; last frame: {last_frame}" if last_frame else ""
    raise BenchError(f"input-ready marker did not appear within {timeout:.0f} s{suffix}")


def wait_for_start(
    log_path: Path, process: subprocess.Popen[Any], pressed: dt.datetime, timeout: float
) -> dt.datetime:
    """Wait until the title logs that its render phases were built."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise BenchError(
                f"game exited after the start key without building its render phases "
                f"(code {process.returncode})"
            )
        with log_path.open("r", encoding="utf-8", errors="replace") as source:
            for raw in source:
                line = strip_ansi(raw)
                if START_ACCEPTED not in line:
                    continue
                stamp = line_timestamp(line)
                if stamp is not None and stamp >= pressed - dt.timedelta(seconds=1):
                    return stamp
        time.sleep(0.25)
    raise BenchError(
        f"the start key was not accepted: render phases were not built within {timeout:.0f} s"
    )


def wait_for_gameplay(
    log_path: Path,
    process: subprocess.Popen[Any],
    accepted: dt.datetime,
    minimum_draws: int,
    timeout: float,
) -> dt.datetime:
    """Wait for the first frame line at or after `accepted` with enough draws.

    The line is the title's once-a-second frame summary; its timestamp anchors
    the measured route after the initial low-draw load frames. The draw count
    does not distinguish cutscenes from gameplay: a cutscene frame above the
    threshold anchors the window too.
    """
    deadline = time.monotonic() + timeout
    last_draws: float | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise BenchError(
                f"game exited before the gameplay anchor (code {process.returncode})"
            )
        with log_path.open("r", encoding="utf-8", errors="replace") as source:
            for raw in source:
                line = strip_ansi(raw)
                stamp = line_timestamp(line)
                if stamp is None or stamp < accepted - dt.timedelta(seconds=1):
                    continue
                match = FRAME_LINE.search(line)
                if match is None:
                    continue
                draws = float(match.group("draws"))
                last_draws = draws
                if draws >= minimum_draws:
                    return stamp
        time.sleep(0.25)
    suffix = f"; last draws/frame: {last_draws:.0f}" if last_draws is not None else ""
    raise BenchError(
        f"gameplay anchor ({minimum_draws} draws/frame) did not appear within "
        f"{timeout:.0f} s{suffix}"
    )


def wait_until(start: dt.datetime, seconds: float, process: subprocess.Popen[Any]) -> None:
    deadline = time.monotonic() + max(0.0, seconds - (utc_now() - start).total_seconds())
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise BenchError(f"game exited during measurement (code {process.returncode})")
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    if process.poll() is not None:
        raise BenchError(f"game exited at the end of measurement (code {process.returncode})")


def close_game(process: subprocess.Popen[Any], window: dict[str, Any], log_path: Path, grace: float) -> str:
    address = str(window.get("address", ""))
    how = "window-close"
    try:
        if not address:
            raise BenchError("no game window to close")
        hypr_repl(f"hl.dispatch(hl.dsp.window.close({{ window = {hypr_window(address)} }}))")
    except BenchError:
        how = "terminate"
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return how
        time.sleep(0.25)
    how = "terminate-group"
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return how
        time.sleep(0.25)
    how = "kill-group"
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    return how


def parse_resources(log_path: Path, start: dt.datetime, end: dt.datetime) -> dict[str, Any]:
    frames: list[dict[str, float]] = []
    summaries: list[dict[str, float]] = []
    memory: list[dict[str, int]] = []
    accounts: list[dict[str, int]] = []
    drops: list[dict[str, float]] = []
    streams: list[dict[str, float]] = []
    pressure_levels: list[int] = []
    warnings = 0
    errors = 0
    closed = False

    with log_path.open("r", encoding="utf-8", errors="replace") as source:
        for raw in source:
            line = strip_ansi(raw)
            stamp = line_timestamp(line)
            if stamp is None or not (start <= stamp < end):
                continue
            if " WARN " in line:
                warnings += 1
            if " ERROR " in line:
                errors += 1
            if WINDOW_CLOSED in line:
                closed = True
            if match := FRAME_LINE.search(line):
                frames.append({key: float(value) for key, value in match.groupdict().items()})
            if match := FRAME_SUMMARY.search(line):
                summaries.append({key: float(value) for key, value in match.groupdict().items()})
            if match := CARD_MEMORY.search(line):
                memory.append({key: int(value) for key, value in match.groupdict().items()})
            if match := HOST_ACCOUNT.search(line):
                account = {key: int(value) for key, value in match.groupdict().items()}
                if kept := KEPT_MEMORY.search(line):
                    account["kept"] = int(kept.group("kept"))
                accounts.append(account)
            if match := DROP_LINE.search(line):
                drops.append({key: float(value) for key, value in match.groupdict().items()})
            if match := STREAM_LINE.search(line):
                streams.append({key: float(value) for key, value in match.groupdict().items() if value is not None})
            if match := PRESSURE.search(line):
                pressure_levels.append(int(match.group("level")))

    def median(values: list[float]) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        middle = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[middle]
        return (ordered[middle - 1] + ordered[middle]) / 2

    def maximum(values: list[float]) -> float | None:
        return max(values) if values else None

    def minimum(values: list[float]) -> float | None:
        return min(values) if values else None

    def total(values: list[float]) -> float | None:
        return sum(values) if values else None

    return {
        "window_start": iso(start),
        "window_end": iso(end),
        "frame_samples": len(frames),
        "frame_summary_windows": len(summaries),
        "fps_sample_median": median([row["fps"] for row in frames]),
        "frame_ms_max": maximum([row["ms"] for row in frames]),
        "prep_ms_median": median([row["prep"] for row in frames]),
        "prep_ms_max": maximum([row["prep"] for row in frames]),
        "draws_median": median([row["draws"] for row in frames]),
        "draws_max": maximum([row["draws"] for row in frames]),
        "gpu_busy_median": median([row["gpu"] for row in frames]),
        "gpu_busy_min": minimum([row["gpu"] for row in frames]),
        "summary_p99_max": maximum([row["p99"] for row in summaries]),
        "summary_longest_max": maximum([row["longest"] for row in summaries]),
        "summary_change_p95_max": maximum([row["change_p95"] for row in summaries]),
        "vram_used_peak_mb": maximum([row["used"] for row in memory]),
        "vram_budget_peak_pct": maximum(
            [100.0 * row["used"] / row["budget"] for row in memory if row["budget"]]
        ),
        "shared_used_peak_mb": maximum([row["shared"] for row in memory]),
        "shared_budget_peak_pct": maximum(
            [100.0 * row["shared"] / row["shared_budget"] for row in memory if row["shared_budget"]]
        ),
        "target_peak_mb": maximum([row["target"] for row in accounts]),
        "kept_mip_peak_mb": maximum([row["kept"] for row in accounts]),
        "heap_free_min_mb": minimum([row["free"] for row in accounts]),
        "looks_over_target": total([row["over"] for row in drops]),
        "looks_total": total([row["looks"] for row in drops]),
        "kept_mips_dropped": total([row["dropped"] for row in drops]),
        "kept_mips_dropped_mb": total([row["dropped_mb"] for row in drops]),
        "stream_refusals_last_line": streams[-1].get("refused") if streams else None,
        "stream_refusal_mb_last_line": streams[-1].get("refused_mb") if streams else None,
        "stream_refusals_peak_line": maximum([row.get("refused", 0) for row in streams]),
        "stream_used_peak_mb": maximum([row.get("used") for row in streams]),
        "stream_budget_peak_mb": maximum([row.get("budget") for row in streams]),
        "pressure_level_max": maximum(pressure_levels),
        "window_closed_logged": closed,
        "warnings": warnings,
        "errors": errors,
    }


def frame_report(log_path: Path, start: dt.datetime, end: dt.datetime, stem: Path) -> dict[str, Any]:
    tool = Path(__file__).resolve().parents[1] / "frame-report" / "frame_report.py"
    command = [sys.executable, str(tool), str(log_path), iso(start), iso(end), str(stem)]
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    report_path = Path(str(stem) + ".json")
    if result.returncode != 0 or not report_path.exists():
        return {
            "ok": False,
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    return {"ok": True, **json.loads(report_path.read_text())}


def build_command(args: argparse.Namespace, exe_windows: str, game_windows: str) -> list[str]:
    command = [
        "umu-run",
        exe_windows,
        "run",
        game_windows,
        "--console",
        args.console,
        "--execute",
        "--stream-budget",
        str(args.stream_budget),
    ]
    if args.card_budget is not None:
        command.extend(["--card-budget", str(args.card_budget)])
    command.extend(args.title_arg)
    return command


def run(args: argparse.Namespace) -> int:
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / f"{args.name}.log"
    meta_path = out_dir / f"{args.name}.run.json"
    resource_path = out_dir / f"{args.name}.resources.json"
    frame_stem = out_dir / f"{args.name}.frame"
    report_path = out_dir / f"{args.name}.frame-report.json"
    video_path = out_dir / f"{args.name}.mp4"
    video_log = out_dir / f"{args.name}.video.log"
    outputs = [
        log_path,
        meta_path,
        resource_path,
        Path(str(frame_stem) + ".json"),
        Path(str(frame_stem) + ".csv"),
        report_path,
    ]
    if args.video:
        outputs.extend((video_path, video_log))
    for path in outputs:
        if path.exists() and not args.force:
            raise BenchError(f"{path} exists; pass --force or use another --name")
    if args.force:
        for path in outputs:
            path.unlink(missing_ok=True)

    exe = args.larp_exe.resolve()
    game = args.game.resolve()
    if not exe.is_file():
        raise BenchError(f"larp executable not found: {exe}")
    if not game.is_file():
        raise BenchError(f"game executable not found: {game}")
    if not shutil.which("umu-run"):
        raise BenchError("umu-run was not found in PATH")
    if not shutil.which("hyprctl"):
        raise BenchError("hyprctl was not found in PATH")
    if not shutil.which("ydotool"):
        raise BenchError("ydotool was not found in PATH")

    exe_windows = to_windows_path(str(exe))
    game_windows = to_windows_path(str(game))
    command = build_command(args, exe_windows, game_windows)

    env = os.environ.copy()
    # A benchmark must not inherit a stale tuning switch from the shell.
    for key in [key for key in env if key.startswith("LARP_")]:
        env.pop(key, None)
    env.update(
        {
            "WINEPREFIX": args.wineprefix,
            "PROTONPATH": args.protonpath,
            "GAMEID": args.gameid,
            "PRESSURE_VESSEL_FILESYSTEMS_RW": args.shared_path,
            "LARP_RESOLUTION": args.resolution,
            "LARP_FRAME_RATE": str(args.frame_rate),
            "LARP_UPSCALER": args.upscaler,
            "LARP_UPSCALER_SCALE": f"{args.upscaler_scale:g}",
            "LARP_DLSS_PATH": args.dlss_path,
            "LARP_CACHE_DIR": args.cache_dir,
            "LARP_DATA_DIR": args.data_dir,
            "LARP_PRELOAD_THREADS": args.preload_threads,
            "LARP_STREAM_BUDGET": str(args.stream_budget),
        }
    )
    if args.card_times:
        env["LARP_CARD_TIMES"] = "1"
    env.update(args.extra_env)

    before = {str(client.get("address")) for client in hypr_clients()}
    started = utc_now()
    shot_dir = args.screenshot_dir
    if shot_dir is None and args.screenshot_every > 0:
        shot_dir = out_dir / f"{args.name}-shots"
    shot_stop = threading.Event()
    shot_thread: threading.Thread | None = None
    video_proc: subprocess.Popen[Any] | None = None
    print(f"[bench] {args.name}: launching {exe.name}", flush=True)
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
        )
        terminated = "natural"
        metadata: dict[str, Any] = {
            "name": args.name,
            "started": iso(started),
            "command": command,
            "exe": str(exe),
            "exe_sha256": file_sha256(exe),
            "game": str(game),
            "git_commit": None,
            "duration_s": args.duration,
            "env": {key: env[key] for key in sorted(env) if key.startswith(("LARP_", "PROTON", "WINE", "GAMEID", "PRESSURE_"))},
            "log": str(log_path),
        }
        try:
            marker, marker_info = wait_for_marker(log_path, process, args.marker_timeout)
            print(f"[bench] input ready at {iso(marker)}", flush=True)
            window = game_window(before, process.pid)
            print(
                f"[bench] window {window.get('address')} pid={window.get('pid')} "
                f"class={window.get('class')!r} title={window.get('title')!r}",
                flush=True,
            )
            focus_window(str(window["address"]))
            time.sleep(args.focus_wait)
            if args.video:
                video_proc = start_video(video_path, window, video_log)
                time.sleep(0.5)
                print(f"[bench] recording {video_path.name} at 30 fps", flush=True)
            screenshot(shot_dir, f"{args.name}-input-ready")
            press_key(args.start_key, args.start_hold_ms)
            pressed = utc_now()
            print(
                f"[bench] start key {args.start_key} at {iso(pressed)}; waiting for the world load",
                flush=True,
            )
            if args.screenshot_every > 0:
                shot_thread = threading.Thread(
                    target=capture_periodically,
                    args=(shot_dir, args.name, args.screenshot_every, shot_stop),
                    daemon=True,
                )
                shot_thread.start()
            time.sleep(0.5)
            screenshot(shot_dir, f"{args.name}-after-start")
            accepted = wait_for_start(log_path, process, pressed, args.start_timeout)
            print(f"[bench] render phases built at {iso(accepted)}", flush=True)
            screenshot(shot_dir, f"{args.name}-world-load")
            gameplay: dt.datetime | None = None
            if args.measure_from == "render":
                measure_start = accepted
            elif args.measure_from == "gameplay":
                gameplay = wait_for_gameplay(
                    log_path,
                    process,
                    accepted,
                    args.gameplay_draws,
                    args.gameplay_timeout,
                )
                measure_start = gameplay
                print(f"[bench] gameplay anchor at {iso(gameplay)}", flush=True)
                screenshot(shot_dir, f"{args.name}-gameplay-start")
            else:
                measure_start = pressed
            print(f"[bench] measuring from {iso(measure_start)}", flush=True)
            wait_until(measure_start, args.duration, process)
            shot_stop.set()
            if shot_thread is not None:
                shot_thread.join(timeout=5)
            measurement_end = measure_start + dt.timedelta(seconds=args.duration)
            stop_video(video_proc)
            terminated = close_game(process, window, log_path, args.close_grace)
            exit_code = process.wait(timeout=10)
            metadata.update(
                {
                    "input_ready": iso(marker),
                    "input_ready_line": marker_info["marker_line"],
                    "input_at": iso(pressed),
                    "start_key": args.start_key,
                    "start_accepted": iso(accepted),
                    "measure_from": args.measure_from,
                    "measure_start": iso(measure_start),
                    "gameplay_at": iso(gameplay) if gameplay is not None else None,
                    "gameplay_draws": args.gameplay_draws if gameplay is not None else None,
                    "measurement_end": iso(measurement_end),
                    "window": window,
                    "video": str(video_path) if args.video else None,
                    "exit_code": exit_code,
                    "termination": terminated,
                }
            )
            print(f"[bench] closed by {terminated}, code {exit_code}", flush=True)
        except Exception as error:
            shot_stop.set()
            if shot_thread is not None:
                shot_thread.join(timeout=5)
            stop_video(video_proc)
            terminated = close_game(process, {"address": ""}, log_path, args.close_grace)
            metadata.update({"error": str(error), "termination": terminated})
            print(f"[bench] failed: {error}", flush=True)
            raise
        finally:
            shot_stop.set()
            if shot_thread is not None and shot_thread.is_alive():
                shot_thread.join(timeout=5)
            stop_video(video_proc)
            if process.poll() is None:
                terminated = close_game(process, {"address": ""}, log_path, args.close_grace)
            try:
                metadata["returncode"] = process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                metadata["returncode"] = None
            try:
                metadata["git_commit"] = command_output(["git", "-C", str(Path(__file__).resolve().parents[2]), "rev-parse", "HEAD"]).strip()
            except BenchError:
                pass
            meta_path.write_text(json.dumps(metadata, indent=2) + "\n")

    start = parse_ts(metadata["measure_start"])
    end = start + dt.timedelta(seconds=args.duration)
    resources = parse_resources(log_path, start, end)
    resource_path.write_text(json.dumps(resources, indent=2) + "\n")
    report = frame_report(log_path, start, end, frame_stem)
    (out_dir / f"{args.name}.frame-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(resources, indent=2), flush=True)
    return 0 if report.get("ok") else 2


def stage(args: argparse.Namespace) -> int:
    """Copy one built larp.exe and its support files to a game-run folder."""
    destination = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(args.larp_exe, destination / "larp.exe")
    if args.shader_replace:
        if (destination / "shader-replace").exists():
            shutil.rmtree(destination / "shader-replace")
        shutil.copytree(args.shader_replace, destination / "shader-replace")
    for name in ("d3d12.dll", "d3d12core.dll", "controls.ini", "bindings.ini"):
        source = args.support_dir / name
        if source.exists():
            shutil.copy2(source, destination / name)
    d3d12 = args.support_dir / "D3D12"
    if d3d12.is_dir():
        if (destination / "D3D12").exists():
            shutil.rmtree(destination / "D3D12")
        shutil.copytree(d3d12, destination / "D3D12")
    print(destination)
    return 0


def parser() -> argparse.ArgumentParser:
    root = Path(__file__).resolve().parents[2]
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--larp-exe", type=Path, required=True, help="built larp.exe")
    common.add_argument("--game", type=Path, required=True, help="game executable")
    common.add_argument("--out-dir", type=Path, required=True, help="log and report folder")
    common.add_argument("--name", required=True, help="run name (used for every output file)")
    common.add_argument("--duration", type=float, default=275.0, help="seconds after the measurement anchor")
    common.add_argument("--force", action="store_true", help="replace an existing run")
    common.add_argument("--marker-timeout", type=float, default=1200.0)
    common.add_argument("--start-timeout", type=float, default=90.0)
    common.add_argument(
        "--measure-from",
        choices=("input", "render", "gameplay"),
        default="input",
        help="anchor the measured window at the start key (input), the end of the render-phase build (render), "
        "or the first frame summary at or above --gameplay-draws (gameplay; skips low-draw load frames, "
        "not cutscenes)",
    )
    common.add_argument(
        "--gameplay-draws",
        type=int,
        default=500,
        help="draws/frame the gameplay anchor waits for (default 500)",
    )
    common.add_argument(
        "--gameplay-timeout",
        type=float,
        default=180.0,
        help="seconds after the render phases to wait for the gameplay anchor",
    )
    common.add_argument(
        "--start-key",
        type=int,
        default=28,
        help="Linux input keycode for confirm (28 Enter; 57 is Space)",
    )
    common.add_argument(
        "--start-hold-ms",
        type=float,
        default=200.0,
        help="hold the start key this long so the title sees it",
    )
    common.add_argument("--focus-wait", type=float, default=0.5)
    common.add_argument("--screenshot-dir", type=Path, help="save screenshots here")
    common.add_argument(
        "--screenshot-every",
        type=float,
        default=0.0,
        help="capture one screenshot every N seconds during the measured route",
    )
    common.add_argument(
        "--video",
        action="store_true",
        help="record the game region at 30 fps and 50 Mbit/s with NVENC",
    )
    common.add_argument("--close-grace", type=float, default=30.0)
    common.add_argument("--wineprefix", default="/home/nazar/Games/umu/umu-ge11")
    common.add_argument(
        "--protonpath",
        default="/home/nazar/.local/share/Steam/compatibilitytools.d/GE-Proton11-6-x86_64",
    )
    common.add_argument("--gameid", default="umu-default")
    common.add_argument("--shared-path", default="/run/media/nazar")
    common.add_argument("--resolution", default="2560x1440")
    common.add_argument("--frame-rate", type=int, default=60)
    common.add_argument("--upscaler", default="dlss")
    common.add_argument("--upscaler-scale", type=float, default=0.667)
    common.add_argument(
        "--dlss-path",
        default=r"Z:\run\media\nazar\Gaaaymes\darner-test\nvidia-sdk\Streamline\bin\x64",
    )
    common.add_argument("--cache-dir", default=r"Z:\run\media\nazar\Gaaaymes\larp-cache")
    common.add_argument(
        "--data-dir", default=r"Z:\run\media\nazar\Gaaaymes\larp-test\data"
    )
    common.add_argument("--preload-threads", default="high")
    common.add_argument("--console", choices=("series-x", "series-s"), default="series-x")
    common.add_argument("--stream-budget", type=int, default=3000)
    common.add_argument("--card-budget", type=int)
    common.add_argument("--card-times", action="store_true")
    common.add_argument("--env", dest="extra_env", action="append", default=[], metavar="KEY=VALUE")
    common.add_argument("--title-arg", action="append", default=[], metavar="ARG")

    top = argparse.ArgumentParser(description=__doc__)
    sub = top.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run", parents=[common], help="run and report one benchmark")
    run_parser.set_defaults(func=run)
    stage_parser = sub.add_parser("stage", help="copy a build and support files")
    stage_parser.add_argument("--larp-exe", type=Path, required=True)
    stage_parser.add_argument("--shader-replace", type=Path, default=root / "target" / "shader-replace")
    stage_parser.add_argument(
        "--support-dir",
        type=Path,
        default=Path("/run/media/nazar/Gaymes/larp-test/exe-ext-20261211"),
    )
    stage_parser.add_argument("--output", type=Path, required=True)
    stage_parser.set_defaults(func=stage)
    return top


def main() -> int:
    args = parser().parse_args()
    if hasattr(args, "extra_env"):
        parsed: dict[str, str] = {}
        for item in args.extra_env:
            if "=" not in item:
                raise SystemExit(f"--env needs KEY=VALUE, got {item!r}")
            key, value = item.split("=", 1)
            parsed[key] = value
        args.extra_env = parsed
    try:
        return args.func(args)
    except BenchError as error:
        print(f"bench: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
