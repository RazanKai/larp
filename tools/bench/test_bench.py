import datetime as dt
import tempfile
import unittest
from pathlib import Path

import bench


def line(stamp: str, text: str) -> str:
    return f"{stamp}  INFO larp_gpu::host: {text}\n"


class BenchParsingTests(unittest.TestCase):
    def test_windows_path_uses_the_z_drive(self):
        self.assertEqual(bench.to_windows_path("/run/media/a b/game.exe"), r"Z:\run\media\a b\game.exe")
        self.assertEqual(bench.to_windows_path(r"D:\games\game.exe"), r"D:\games\game.exe")

    def test_hyprland_window_selector_rejects_injection(self):
        self.assertEqual(bench.hypr_window("0xabc"), "hl.get_window('address:0xabc')")
        with self.assertRaises(bench.BenchError):
            bench.hypr_window("0xabc')) or hl.dsp.exit() or hl.get_window('x")

    def test_gameplay_anchor_skips_menu_frames_and_takes_enough_draws(self):
        accepted = dt.datetime(2026, 12, 12, 3, 30, 1, tzinfo=dt.timezone.utc)

        class Alive:
            returncode = None

            def poll(self):
                return None

        first = accepted + dt.timedelta(seconds=4)
        second = accepted + dt.timedelta(seconds=9)
        text = line(
            first.isoformat().replace("+00:00", "Z"),
            "60.0 fps, 16.7 ms/frame (0.0 ms preparing: copies 0.0 ms 0.0 MB; "
            "0.0 ms on the GPU; 0.0 ms copying back 0.0 MB), 400 draws/frame; "
            "dropped per frame: 0 without a host pipeline (0 being made), 0 "
            "indirect executions; the card about 10% busy",
        ) + line(
            second.isoformat().replace("+00:00", "Z"),
            "30.0 fps, 33.0 ms/frame (4.0 ms preparing: copies 0.1 ms 0.2 MB; "
            "0.0 ms on the GPU; 0.0 ms copying back 0.0 MB), 900 draws/frame; "
            "dropped per frame: 0 without a host pipeline (0 being made), 0 "
            "indirect executions; the card about 90% busy",
        )
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "run.log"
            log.write_text(text)
            got = bench.wait_for_gameplay(log, Alive(), accepted, 500, 1.0)
        self.assertEqual(got, second)

    def test_resources_are_limited_to_the_measurement_window(self):
        start = dt.datetime(2026, 12, 11, 4, 15, 2, tzinfo=dt.timezone.utc)
        end = start + dt.timedelta(seconds=8)
        text = (
            line(
                "2026-12-11T04:15:01Z",
                "60.0 fps, 16.7 ms/frame (1.0 ms preparing: copies 0.0 ms 0.0 MB; "
                "0.0 ms on the GPU; 0.0 ms copying back 0.0 MB), 10 draws/frame; "
                "dropped per frame: 0 without a host pipeline (0 being made), 0 "
                "indirect executions; the card about 10% busy",
            )
            + line(
                "2026-12-11T04:15:05Z",
                "30.0 fps, 33.0 ms/frame (4.0 ms preparing: copies 0.1 ms 0.2 MB; "
                "0.0 ms on the GPU; 0.0 ms copying back 0.0 MB), 4000 draws/frame; "
                "dropped per frame: 0 without a host pipeline (0 being made), 0 "
                "indirect executions; the card about 90% busy",
            )
            + line(
                "2026-12-11T04:15:06Z",
                "times between presents over 60 frames: shortest 20.0 ms, median "
                "33.0, 95th percentile 40.0, 99th 50.0, longest 60.0; change from "
                "one to the next: median 1.0 ms, 95th percentile 5.0, largest 20.0",
            )
            + line(
                "2026-12-11T04:15:07Z",
                "  card memory, the system's count: the card's own in use 9000 MB "
                "of a budget of 11000 MB, the PC's shared with the card in use 500 "
                "MB of 17000 MB",
            )
            + line(
                "2026-12-11T04:15:08Z",
                "since the last line: 1 of 2 looks over the target, 100 kept "
                "textures dropped for it (12.5 MB)",
            )
            + line(
                "2026-12-11T04:15:09Z",
                "streamed memory: 123 refusals of 45.0 MB in all for the title's "
                "budget and 0 of 0.0 MB for room in the arena in the last 60 s "
                "(in use 2500.0 MB of a 3000.0 MB budget, asked for at launch)",
            )
            + line(
                "2026-12-11T04:15:11Z",
                "60.0 fps, 16.7 ms/frame (1.0 ms preparing: copies 0.0 ms 0.0 MB; "
                "0.0 ms on the GPU; 0.0 ms copying back 0.0 MB), 10 draws/frame; "
                "dropped per frame: 0 without a host pipeline (0 being made), 0 "
                "indirect executions; the card about 10% busy",
            )
        )
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "run.log"
            log.write_text(text)
            resources = bench.parse_resources(log, start, end)
        self.assertEqual(resources["frame_samples"], 1)
        self.assertEqual(resources["draws_max"], 4000.0)
        self.assertEqual(resources["prep_ms_median"], 4.0)
        self.assertEqual(resources["gpu_busy_median"], 90.0)
        self.assertEqual(resources["summary_p99_max"], 50.0)
        self.assertEqual(resources["vram_used_peak_mb"], 9000)
        self.assertEqual(resources["shared_used_peak_mb"], 500)
        self.assertEqual(resources["looks_over_target"], 1.0)
        self.assertEqual(resources["looks_total"], 2.0)
        self.assertEqual(resources["kept_mips_dropped"], 100.0)
        self.assertEqual(resources["kept_mips_dropped_mb"], 12.5)
        self.assertEqual(resources["stream_refusals_last_line"], 123.0)
        self.assertEqual(resources["stream_used_peak_mb"], 2500.0)

    def test_input_marker_has_a_timestamp(self):
        text = (
            "2026-12-11T04:15:02.398528Z  INFO larp_gpu::pipeline::make: "
            "pipelines: every queued one is made, the title gets its input made=1\n"
        )
        stamp = bench.line_timestamp(bench.strip_ansi(text))
        self.assertIsNotNone(stamp)
        self.assertEqual(stamp.second, 2)


class CompareLoadingTests(unittest.TestCase):
    def test_missing_frame_report_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(SystemExit):
                __import__("compare").load_run("nope", Path(folder))


if __name__ == "__main__":
    unittest.main()
