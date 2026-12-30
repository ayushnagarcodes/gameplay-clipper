"""Unit tests for clipper.py. FFmpeg and Gemini are faked, so no GPU, API key, or video is needed.

Run from the repository root: python -m unittest discover tests
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clipper
from google.genai.errors import APIError

try:
    import httpx2 as httpx  # Used by newer google-genai releases.
except ImportError:
    import httpx

ENCODERS = {"rtx": "h264_nvenc libx264", "mac": "h264_videotoolbox libx264", "cpu": "libx264"}


def highlight(start: str, end: str, score: int = 8, title: str = "clip") -> clipper.HighlightClip:
    return clipper.HighlightClip(
        start_time=start, end_time=end, title=title, event_type="fight", reason=start, hype_score=score
    )


class FakeFFmpeg:
    """Stands in for subprocess.run: records commands and writes placeholder outputs."""

    def __init__(self, encoders: str = ENCODERS["rtx"], fail=lambda cmd: False, dims=None, scan=b""):
        self.encoders, self.fail, self.dims, self.commands = encoders, fail, dims or {}, []
        self.scan = scan  # Raw bytes for the thumbnail scan.

    def __call__(self, cmd, **_):
        ok = SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd[0] == "ffprobe":
            size = self.dims.get(Path(cmd[-1]).name, "1920x1080")
            ok.stdout = "600.0" if "format=duration" in cmd else size
            return ok
        if "-encoders" in cmd:
            ok.stdout = self.encoders
            return ok
        self.commands.append(cmd)
        if self.fail(cmd):
            return SimpleNamespace(returncode=1, stdout="", stderr="simulated failure")
        if "rawvideo" in cmd:
            ok.stdout = self.scan
        for arg in cmd[1:]:
            if arg.endswith((".mp4", ".jpg")) and cmd[cmd.index(arg) - 1] != "-i":
                Path(arg).write_text("OUTPUT")
        return ok


class ClipperTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.video = self.make_source("raw/07.mp4")
        self.patch("time.sleep")
        self.patch("PROJECT_DIR", self.tmp / "project")
        self.patch("shutil.which", side_effect=lambda tool: f"/bin/{tool}")
        self.patch("load_dotenv")

    def patch(self, target, *args, **kwargs):
        patcher = mock.patch(f"clipper.{target}", *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def make_source(self, name: str) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("SOURCE")
        return path

    def cli(self, *args, ffmpeg: FakeFFmpeg | None = None, platform: str = "win32"):
        """Run the CLI and return (exit code, stdout, stderr, ffmpeg)."""
        ffmpeg = ffmpeg or FakeFFmpeg()
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch("clipper.subprocess.run", ffmpeg),
            mock.patch("clipper.sys.platform", platform),
            mock.patch.object(sys, "argv", ["clipper.py", *map(str, args)]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = clipper.main()
        return code, out.getvalue(), err.getvalue(), ffmpeg


class SourceSafetyTests(ClipperTestCase):
    def test_merge_refuses_to_overwrite_its_own_input(self):
        first, second = self.make_source("game/horizontal/01.mp4"), self.make_source("game/horizontal/02.mp4")
        code, _, err, ffmpeg = self.cli("--merge", first, second, "--accurate", "--sequential", "--out-folder", self.tmp / "game")
        self.assertEqual(code, 1)
        self.assertIn("Refusing to overwrite source", err)
        self.assertEqual((first.read_text(), ffmpeg.commands), ("SOURCE", []))

    def test_merge_output_name_cannot_be_a_path(self):
        other = self.make_source("raw/08.mp4")
        for name in (str(self.video), "../raw/07.mp4", "..\\raw\\07.mp4"):
            code, _, err, _ = self.cli("--merge", self.video, other, "--output-name", name, "--out-folder", self.tmp / "out")
            self.assertEqual(code, 1, name)
            self.assertIn("plain filename", err)
        self.assertEqual(self.video.read_text(), "SOURCE")

    def test_cut_refuses_to_overwrite_its_input(self):
        source = self.make_source("game/horizontal/01.mp4")
        code, _, err, ffmpeg = self.cli(source, "--clips", "0-5", "--sequential", "--out-folder", self.tmp / "game")
        self.assertEqual((code, ffmpeg.commands, source.read_text()), (1, [], "SOURCE"))
        self.assertIn("Refusing to overwrite source", err)

    def test_hard_link_to_source_is_detected(self):
        link = self.tmp / "link.mp4"
        link.hardlink_to(self.video)
        with self.assertRaises(clipper.UsageError):
            clipper.ensure_not_source(link, [self.video])


class TimestampTests(ClipperTestCase):
    def test_parse_timestamp(self):
        for text, expected in {"5": 5, "01:15.5": 75.5, "75:30": 4530, "1:02:03": 3723}.items():
            self.assertEqual(clipper.parse_timestamp(text), expected)
        for bad in ("", "1:2:3:4", "20.5s", "nan", "inf", "-5"):
            with self.assertRaises(ValueError, msg=bad):
                clipper.parse_timestamp(bad)

    def test_open_ended_manual_ranges(self):
        specs = ["02:52-", "02:52-end", "-01:22", "00:00-"]
        segments = clipper.parse_manual_clip_specs(specs, pad_seconds=0, duration=600.0)
        self.assertEqual([(s.start_sec, s.end_sec) for s in segments], [(172, 600), (172, 600), (0, 82), (0, 600)])

    def test_open_ended_range_needs_a_duration(self):
        with self.assertRaisesRegex(clipper.UsageError, "duration is unknown"):
            clipper.parse_manual_clip_specs(["02:52-"], pad_seconds=0, duration=None)

    def test_bad_range_is_a_readable_error(self):
        code, _, err, _ = self.cli(self.video, "--clips", "abc-01:00")
        self.assertEqual(code, 1)
        self.assertIn("Error: Invalid range 'abc-01:00'", err)


class SegmentTests(ClipperTestCase):
    # The three Hellblade "07" highlights that used to chain into one 2:35 clip.
    HELLBLADE_07 = [("06:27", "07:18"), ("07:20", "08:15"), ("08:18", "08:58")]

    def spans(self, clips, **kwargs):
        options = {"min_score": 7, "pad_seconds": 2.0, "duration": 600.0, **kwargs}
        with contextlib.redirect_stderr(io.StringIO()):
            return [(s.start_sec, s.end_sec) for s in clipper.prepare_segments(clips, **options)]

    def test_neighbours_do_not_chain_past_the_limit(self):
        clips = [highlight(*span) for span in self.HELLBLADE_07]
        self.assertEqual(self.spans(clips), [(385, 440), (438, 497), (496, 540)])
        self.assertEqual(self.spans(clips, max_clip_len=None), [(385, 540)])

    def test_short_neighbours_still_merge(self):
        self.assertEqual(self.spans([highlight("00:10", "00:20"), highlight("00:23", "00:30")]), [(8, 32)])

    def test_padding_does_not_widen_the_merge_gap(self):
        self.assertEqual(len(self.spans([highlight("00:10", "00:20"), highlight("00:25", "00:30")])), 2)

    def test_single_long_clip_is_kept_whole(self):
        self.assertEqual(self.spans([highlight("01:00", "03:00"), highlight("01:10", "01:20")]), [(58, 182)])

    def test_bad_clips_are_skipped_not_fatal(self):
        clips = [highlight("00:10", "00:20"), highlight("20.5s", "00:40"), highlight("00:50", "00:45"), highlight("11:00", "11:20")]
        self.assertEqual(self.spans(clips), [(8, 22)])


class FakeGemini:
    def __init__(self, states=("ACTIVE",), responses=()):
        self.states, self.responses, self.deleted = list(states), list(responses), []
        self.files = SimpleNamespace(upload=self.upload, get=self.get, delete=lambda name: self.deleted.append(name))
        self.models = SimpleNamespace(generate_content=self.generate)
        self.calls = 0

    def upload(self, file):
        return SimpleNamespace(name="files/abc", state="PROCESSING")

    def get(self, name):
        state = self.states.pop(0)
        if isinstance(state, BaseException):
            raise state
        return SimpleNamespace(name=name, state=state, error="bad video")

    def generate(self, **_):
        self.calls += 1
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def gemini_response(clips):
    usage = SimpleNamespace(prompt_token_count=60000, candidates_token_count=500, total_token_count=60500)
    return SimpleNamespace(parsed=clips, text=None, usage_metadata=usage)


class GeminiTests(ClipperTestCase):
    def setUp(self):
        super().setUp()
        stderr = contextlib.redirect_stderr(io.StringIO())
        stderr.__enter__()
        self.addCleanup(stderr.__exit__, None, None, None)

    def test_transient_errors_are_retried(self):
        errors = [APIError(code, {"error": {"message": "busy"}}) for code in (429, 503, 500, 504)]
        client = FakeGemini(responses=[*errors, gemini_response([highlight("00:10", "00:20")])])
        clips, usage = clipper.analyze_video_with_retry(client, None, "model", None)
        self.assertEqual((client.calls, len(clips), usage["total_token_count"]), (5, 1, 60500))

    def test_permanent_errors_are_not_retried(self):
        client = FakeGemini(responses=[APIError(400, {"error": {"message": "bad request 429"}})])
        with self.assertRaises(APIError):
            clipper.analyze_video_with_retry(client, None, "model", None)
        self.assertEqual(client.calls, 1)

    def test_timeouts_and_dropped_connections_are_retried(self):
        for error in (httpx.ReadTimeout("slow"), httpx.ConnectError("offline"), httpx.RemoteProtocolError("dropped")):
            client = FakeGemini(responses=[error, gemini_response([])])
            clipper.analyze_video_with_retry(client, None, "model", None)
            self.assertEqual(client.calls, 2, error)

    def test_repeated_timeouts_give_up_early_with_a_readable_error(self):
        for error in (httpx.ReadTimeout("slow"), APIError(504, {"error": {"message": "deadline"}})):
            client = FakeGemini(responses=[error] * 5)
            with self.assertRaisesRegex(clipper.UsageError, "did not answer in time"):
                clipper.analyze_video_with_retry(client, None, "model", None)
            self.assertEqual(client.calls, 2, error)

    def test_malformed_items_are_skipped_when_sdk_cannot_parse(self):
        good = highlight("00:10", "00:20").model_dump()
        response = SimpleNamespace(parsed=None, text=json.dumps([good, {**good, "hype_score": 99}, {}]), usage_metadata=None)
        clips, usage = clipper.analyze_video_with_retry(FakeGemini(responses=[response]), None, "model", None)
        self.assertEqual((len(clips), usage), (1, None))

    def test_remote_file_is_deleted_when_processing_fails_or_is_interrupted(self):
        for states in (["PROCESSING", "FAILED"], [KeyboardInterrupt()], [APIError(400, {})]):
            client = FakeGemini(states=states)
            with self.assertRaises(BaseException):
                clipper.upload_and_wait_active(client, self.video)
            self.assertEqual(client.deleted, ["files/abc"])


class AutoModeTests(ClipperTestCase):
    def setUp(self):
        super().setUp()
        self.patch("os.getenv", return_value="test-key")
        self.out = self.tmp / "out"
        self.report = self.out / "clips_report_auto.json"

    def run_auto(self, clips, *args, **kwargs):
        self.gemini = FakeGemini(responses=[gemini_response(clips)])
        with mock.patch("clipper.genai.Client", return_value=self.gemini):
            return self.cli(self.video, "--out-folder", self.out, "--sequential", *args, **kwargs)

    def vertical_files(self):
        return sorted(p.name for p in (self.out / "vertical").glob("*.mp4"))

    def test_exports_all_presets_and_records_tokens(self):
        ffmpeg = FakeFFmpeg(dims={"07.mp4": "3840x2160"})
        code, *_ = self.run_auto([highlight("00:10", "00:20")], ffmpeg=ffmpeg)
        self.assertEqual((code, len(self.vertical_files())), (0, 4))
        report = json.loads(self.report.read_text())
        self.assertEqual(report["token_usage"]["total_token_count"], 60500)
        self.assertEqual(self.gemini.deleted, ["files/abc"])
        self.assertEqual(list((self.tmp / "project" / "temp").iterdir()), [])

    def test_gemini_client_gets_a_timeout_and_a_stall_cleans_up(self):
        gemini = FakeGemini(responses=[httpx.ReadTimeout("slow")] * 2)
        with mock.patch("clipper.genai.Client", return_value=gemini) as client:
            code, _, err, _ = self.cli(self.video, "--out-folder", self.out, "--ai-timeout", "90")
        self.assertEqual((code, client.call_args.kwargs["http_options"].timeout), (1, 90_000))
        self.assertIn("Error: Gemini model", err)
        self.assertEqual(gemini.deleted, ["files/abc"])
        self.assertEqual(list((self.tmp / "project" / "temp").iterdir()), [])

    def test_manual_run_keeps_the_auto_report(self):
        self.run_auto([highlight("00:10", "00:20")])
        before = self.report.read_text()
        self.cli(self.video, "--clips", "0-", "--sequential", "--out-folder", self.out)
        self.assertEqual(self.report.read_text(), before)
        self.assertTrue((self.out / "clips_report_manual.json").is_file())

    def test_analysis_survives_a_failed_export(self):
        broken = FakeFFmpeg(fail=lambda cmd: "-filter_complex" in cmd)
        with self.assertRaises(RuntimeError):
            self.run_auto([highlight("00:10", "00:20")], ffmpeg=broken)
        self.assertEqual(len(json.loads(self.report.read_text())["detected_clips"]), 1)

    def test_from_report_reuses_settings_without_gemini(self):
        self.run_auto([highlight("00:10", "00:20"), highlight("01:00", "01:10", score=5)], "--dry-run", "--pad", "1", "--crop-bars")
        with mock.patch("clipper.genai.Client", side_effect=AssertionError("Gemini must not be called")):
            code, *_ = self.cli("--from-report", self.report)
            self.assertEqual((code, self.vertical_files()), (0, ["01_9x16-1x1-blur.mp4", "01_9x16-blur.mp4"]))
            code, *_ = self.cli("--from-report", self.report, "--min-score", "5", "--format", "9x16-crop")
        report = json.loads(self.report.read_text())
        self.assertEqual((code, report["min_score"], report["pad_seconds"], report["crop_bars"]), (0, 5, 1.0, True))
        self.assertEqual((len(report["detected_clips"]), len(report["exported_clips"])), (2, 2))
        self.assertEqual(report["token_usage"]["total_token_count"], 60500)

    def test_from_report_rejects_other_reports_and_moved_videos(self):
        self.cli(self.video, "--clips", "0-5", "--out-folder", self.out)
        code, _, err, _ = self.cli("--from-report", self.out / "clips_report_manual.json")
        self.assertEqual(code, 1)
        self.assertIn("needs a report from AI mode", err)

        self.run_auto([highlight("00:10", "00:20")], "--dry-run")
        moved = self.video.rename(self.tmp / "moved.mp4")
        code, _, err, _ = self.cli("--from-report", self.report)
        self.assertEqual(code, 1)
        self.assertIn("Pass its current path", err)
        self.assertEqual(self.cli(moved, "--from-report", self.report)[0], 0)


class BlackBarTests(ClipperTestCase):
    """The fake recording is 600s long; box_at(seconds) says what cropdetect sees there."""

    def crop_for(self, box_at, start, end):
        def ffmpeg(cmd, **_):
            if cmd[0] == "ffprobe":
                return SimpleNamespace(returncode=0, stdout="600.0" if "format=duration" in cmd else "1920x1080", stderr="")
            box = box_at(clipper.parse_timestamp(cmd[cmd.index("-ss") + 1]))
            return SimpleNamespace(returncode=0, stdout="", stderr=f"crop={box}" if box else "")

        with mock.patch("clipper.subprocess.run", ffmpeg):
            return clipper.BlackBars(self.video).crop_for(start, end)

    def test_dark_scenes_do_not_change_the_crop(self):
        for dark_box in ("1696:802:142:140", "1920:884:0:140", "400:300:0:0", None):
            box = self.crop_for(lambda t, dark=dark_box: dark if 100 < t < 110 else "1920:802:0:140", 101, 109)
            self.assertEqual(box, "crop=1920:802:0:140", dark_box)

    def test_full_screen_parts_of_a_letterboxed_recording_are_not_cropped(self):
        self.assertIsNone(self.crop_for(lambda t: "1920:1080:0:0" if t < 100 else "1920:802:0:140", 10, 60))

    def test_dark_scenes_in_a_full_screen_game_are_not_cropped(self):
        for dark_box in ("1582:1080:332:0", "1920:900:0:0", "1700:940:40:140", None):
            for dark_until in (110, 600):  # One dark clip, then a recording that is dark throughout.
                box = self.crop_for(lambda t, d=dark_box, end=dark_until: d if t < end else "1920:1080:0:0", 10, 100)
                self.assertIsNone(box, (dark_box, dark_until))

    def test_recording_without_bars(self):
        self.assertIsNone(self.crop_for(lambda t: "1920:1072:0:4", 10, 60))
        # A letterboxed cutscene in a full-screen game is still cropped, as before.
        self.assertEqual(
            self.crop_for(lambda t: "1920:802:0:140" if t < 100 else "1920:1080:0:0", 10, 60), "crop=1920:802:0:140"
        )


class VerticalPresetTests(ClipperTestCase):
    CROP, TALL, SQUARE, WIDE = "9x16-crop", "9x16-4x5-blur", "9x16-1x1-blur", "9x16-blur"

    def test_presets_that_would_look_the_same_are_skipped(self):
        everything = {self.CROP, self.TALL, self.SQUARE, self.WIDE}
        for size, expected in (
            ((1920, 802), {self.SQUARE, self.WIDE}),  # 1080p with black bars removed
            ((1920, 1080), {self.SQUARE, self.WIDE}),
            ((2560, 1200), {self.TALL, self.SQUARE, self.WIDE}),
            ((2560, 1440), everything),
            ((3840, 2160), everything),
            (None, everything),
        ):
            self.assertEqual(set(clipper.distinct_presets(size)), expected, size)

    def test_a_preset_asked_for_by_name_is_always_exported(self):
        out = self.tmp / "out"
        code, *_ = self.cli(self.video, "--clips", "0-5", "--sequential", "--format", self.CROP, "--out-folder", out)
        self.assertEqual((code, [p.name for p in (out / "vertical").iterdir()]), (0, ["01_9x16-crop.mp4"]))

    def test_the_picture_is_never_enlarged(self):
        # "increase" covers a box that is never larger than the source, so the scale is at most 1.
        for fmt in clipper.VERTICAL_FORMATS:
            self.assertRegex(clipper.foreground_filter(fmt), r"^scale='min\(iw,1080\)':'min\(ih,\d+\)':force", fmt)


class EncoderTests(ClipperTestCase):
    UHD = {"07.mp4": "3840x2160"}  # Tall enough for all 4 presets to differ.
    NVENC = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "19", "-b:v", "0", "-pix_fmt", "yuv420p"]

    def export(self, ffmpeg, platform, *args):
        code, _, _, ffmpeg = self.cli(
            self.video, "--clips", "0-5", "--sequential", "--out-folder", self.tmp / "out", *args, ffmpeg=ffmpeg, platform=platform
        )
        self.assertEqual(code, 0)
        return [cmd[cmd.index("-c:v") + 1] for cmd in ffmpeg.commands]

    def test_encoder_choice_per_machine(self):
        for machine, platform, expected in (
            ("rtx", "win32", "h264_nvenc"),
            ("rtx", "linux", "h264_nvenc"),
            ("mac", "darwin", "h264_videotoolbox"),
            ("mac", "win32", "libx264"),
            ("cpu", "darwin", "libx264"),
        ):
            used = self.export(FakeFFmpeg(ENCODERS[machine]), platform, "--accurate")
            self.assertEqual(used, [expected], (machine, platform))
        self.assertEqual(self.export(FakeFFmpeg(), "win32", "--accurate", "--cpu-encode"), ["libx264"])

    def test_nvenc_flags_are_unchanged(self):
        self.assertEqual(clipper.build_video_encode_args("h264_nvenc"), self.NVENC)

    def test_all_presets_share_one_decode(self):
        ffmpeg = FakeFFmpeg(dims=self.UHD)
        self.export(ffmpeg, "win32", "--all-vertical")
        (cmd,) = ffmpeg.commands
        self.assertEqual((cmd.count("-i"), cmd.count("h264_nvenc")), (1, 4))

    def test_single_pass_failure_falls_back_to_separate_gpu_exports(self):
        ffmpeg = FakeFFmpeg(fail=lambda cmd: cmd.count("h264_nvenc") > 1, dims=self.UHD)
        self.assertEqual(self.export(ffmpeg, "win32", "--all-vertical"), ["h264_nvenc"] * 5)

    def test_gpu_failure_falls_back_to_cpu(self):
        ffmpeg = FakeFFmpeg(fail=lambda cmd: "h264_nvenc" in cmd)
        self.assertEqual(self.export(ffmpeg, "win32", "--accurate"), ["h264_nvenc", "libx264"])

    def test_proxy_decode_uses_cuda_except_on_macos(self):
        for platform, uses_cuda in (("win32", True), ("linux", True), ("darwin", False)):
            ffmpeg = FakeFFmpeg()
            with (
                mock.patch("clipper.subprocess.run", ffmpeg),
                mock.patch("clipper.sys.platform", platform),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                clipper.create_proxy_video(self.video, self.tmp / "proxy.mp4")
            (cmd,) = ffmpeg.commands
            self.assertEqual("cuda" in cmd, uses_cuda, platform)


class ThumbnailTests(ClipperTestCase):
    def setUp(self):
        super().setUp()
        self.folder = self.tmp / "07 - [Draugr] Fight"
        for name in ("horizontal/01.mp4", "vertical/01_9x16-crop.mp4", "vertical/01_9x16-blur.mp4", "vertical/02_9x16-crop.mp4"):
            self.make_source(f"{self.folder.name}/{name}")

    def saved(self, folder=None):
        return sorted(p.name for p in ((folder or self.folder) / "thumbnails").glob("*"))

    def test_one_thumbnail_per_clip_and_preset(self):
        code, _, _, ffmpeg = self.cli(
            "--thumbnail", f"{self.folder}/horizontal/01.mp4@02:15", f"{self.folder}/vertical/01_*.mp4@00:12.5"
        )
        self.assertEqual((code, self.saved()), (0, ["01.jpg", "01_9x16-blur.jpg", "01_9x16-crop.jpg"]))
        times = [cmd[cmd.index("-ss") + 1] for cmd in ffmpeg.commands]
        self.assertEqual(times, ["00:02:15.000", "00:00:12.500", "00:00:12.500"])

    def test_raw_recording_never_gets_files_next_to_it(self):
        self.cli("--thumbnail", f"{self.video}@00:12", "--output-dir", self.tmp / "out")
        self.assertEqual(self.saved(self.tmp / "out" / "07"), ["07.jpg"])
        self.assertEqual(list(self.video.parent.iterdir()), [self.video])

    def test_bad_specs_are_readable_errors(self):
        clip = f"{self.folder}/horizontal/01.mp4"
        for specs, message in (
            ([clip], "Expected FILE@TIME"),
            ([f"{clip}@abc"], "Unsupported timestamp"),
            ([f"{clip}@10:00"], "past the end"),
            ([f"{self.folder}/vertical/09_*.mp4@00:01"], "not found"),
            ([f"{clip}@00:01", f"{clip}@00:02"], "one time per clip"),
        ):
            code, _, err, ffmpeg = self.cli("--thumbnail", *specs)
            self.assertEqual((code, ffmpeg.commands), (1, []), specs)
            self.assertIn(message, err)

    def test_failed_thumbnail_keeps_the_previous_one(self):
        previous = self.make_source(f"{self.folder.name}/thumbnails/01.jpg")
        with self.assertRaises(RuntimeError):
            self.cli("--thumbnail", f"{self.folder}/horizontal/01.mp4@00:01", ffmpeg=FakeFFmpeg(fail=lambda cmd: True))
        self.assertEqual((previous.read_text(), self.saved()), ("SOURCE", ["01.jpg"]))


def scan_frame(edges: int | dict[int, int], level: int | dict[int, int] = 80, motion: int = 5, rest: int = 4) -> bytes:
    """One scanned frame: grids of edge strength, gray level, and motion. A dict sets single cells."""
    cells = clipper.THUMBNAIL_GRID[0] * clipper.THUMBNAIL_GRID[1]
    grid = [rest] * cells if isinstance(edges, dict) else [edges] * cells
    levels = [40] * cells if isinstance(level, dict) else [level] * cells
    for values, changes in ((grid, edges), (levels, level)):
        for cell, value in changes.items() if isinstance(changes, dict) else ():
            values[cell] = value
    return b"".join(bytes([v] * 3) for v in (*grid, *levels)) + bytes([motion] * cells * 3)


class FindThumbnailTests(ClipperTestCase):
    def setUp(self):
        super().setUp()
        self.out = self.tmp / "out"
        self.report = self.out / "clips_report_auto.json"
        self.write_report()
        self.key = self.patch("os.getenv", return_value="test-key")
        # The clip's 40 seconds, with detail rising and falling.
        self.scan = b"".join(scan_frame(20 + i % 60, level=60 + i % 40, motion=5 + i % 15) for i in range(120))

    def write_report(self, **changes):
        clip = {"start_sec": 60.0, "end_sec": 100.0, "output_file": "C:\\out\\vertical\\02_9x16-crop.mp4\nC:\\out\\x.mp4"}
        report = {"mode": "auto", "input_video": str(self.video), "output_format": "all-vertical", "exported_clips": [clip]}
        self.report.parent.mkdir(exist_ok=True)
        self.report.write_text(json.dumps({**report, **changes}))

    def find(self, *args, gemini=None):
        with mock.patch("clipper.genai.Client", return_value=gemini, side_effect=None if gemini else AssertionError("no Gemini")):
            return self.cli("--find-thumbnails", self.report, *args, ffmpeg=FakeFFmpeg(scan=self.scan))

    def saved(self):
        return sorted(p.name for p in (self.out / "thumbnails").glob("*.jpg"))

    @staticmethod
    def pick(frame, score=8, focus_x=0.5):
        return clipper.ThumbnailPick(frame=frame, score=score, focus_x=focus_x, reason="clear")

    def test_agent_review_only_saves_candidates_and_never_calls_gemini(self):
        code, out, _, _ = self.find("--agent-review")
        ids = [c["id"] for c in json.loads(out)[0]["candidates"]]
        self.assertEqual((code, ids), (0, [f"v02-{n:02d}" for n in range(1, 13)]))
        self.assertEqual(self.saved(), [])
        self.assertTrue((self.out / "thumbnails/candidates/v02-sheet1.jpg").is_file())
        self.assertEqual(list(self.video.parent.iterdir()), [self.video])

        self.find("--agent-review", "--round", "2")
        self.assertIn("v02-13", clipper.load_candidates(self.out))
        self.assertIn("v02-01", clipper.load_candidates(self.out))

    def test_pick_crops_around_the_subject_and_keeps_the_clip_shape(self):
        self.find("--agent-review")
        for args, crop, size in (
            (["v02-03"], "crop=1080:1080:420:0", "1080:1920"),
            (["v02-03.jpg@1"], "crop=1080:1080:840:0", "1080:1920"),
            (["v02-03@0", "--format", "original"], "crop=1920:1080:0:0", "min(1920,iw)"),
        ):
            code, _, _, ffmpeg = self.find("--pick", *args)
            graph = ffmpeg.commands[-1][ffmpeg.commands[-1].index("-vf") + 1]
            self.assertEqual((code, self.saved()), (0, ["v02-03.jpg"]))
            self.assertTrue(graph.startswith(crop) and size in graph, graph)

    def test_gemini_tries_new_frames_until_some_are_good_enough(self):
        answers = [gemini_response([self.pick(1, score=6)]), gemini_response([self.pick(2), self.pick(99), self.pick(5, 9)])]
        gemini = FakeGemini(responses=answers)
        code, out, _, _ = self.find(gemini=gemini)
        self.assertEqual((code, gemini.calls, self.saved()), (0, 2, ["v02-14.jpg", "v02-17.jpg"]))
        self.assertEqual([t["score"] for t in json.loads(out)[0]["thumbnails"]], [9, 8])

    def test_gemini_may_find_nothing(self):
        gemini = FakeGemini(responses=[gemini_response([])] * 3)
        code, _, err, _ = self.find(gemini=gemini)
        self.assertEqual((code, gemini.calls, self.saved()), (0, 3, []))
        self.assertIn("no frame was good enough", err)

    def test_candidates_survive_without_a_key_or_an_answer(self):
        self.key.return_value = ""
        code, _, err, _ = self.find()
        self.assertEqual((code, "No GEMINI_API_KEY" in err), (0, True))
        self.assertEqual(len(clipper.load_candidates(self.out)), 12)

        self.key.return_value = "test-key"
        code, _, err, _ = self.find(gemini=FakeGemini(responses=[httpx.ReadTimeout("slow")] * 2))
        self.assertEqual((code, "choose with --pick" in err), (1, True))

    def rank(self, *frames, start=10.0, end=11.0, style="balanced"):
        target = clipper.ThumbnailTarget("h01", self.video, start, end, self.out, "original")
        ffmpeg = FakeFFmpeg(scan=b"".join(frames))
        with mock.patch("clipper.subprocess.run", ffmpeg):
            ranked = clipper.rank_thumbnail_frames(target, None, style)
        return [round((time - start) * clipper.THUMBNAIL_SCAN_FPS) for time, _ in ranked], ffmpeg.commands[-1]

    def test_the_better_frame_wins(self):
        middle = range(1000, 1120)  # Enough cells to look like detail, not a few sparks.
        runes = dict.fromkeys(range(120), 90)
        detailed = scan_frame(45, motion=3)
        for name, bad, good in (
            ("sparks on a flat picture", scan_frame({c: 255 for c in middle[:3]}), scan_frame(40)),
            ("a smeared view of detailed scenery", scan_frame(15, motion=40), detailed),
            ("runes over the picture", scan_frame(runes, dict.fromkeys(runes, 200), rest=45), scan_frame(40, level=40)),
            ("too dark to read", scan_frame(41, level=9), scan_frame(40, level=45)),
        ):
            for style in clipper.THUMBNAIL_STYLES:
                with self.subTest(name, style=style):
                    order, _ = self.rank(bad, good, bad, bad, style=style)
                    self.assertEqual(order[0], 1)

    def test_sharp_edges_at_the_sides_are_not_mistaken_for_runes(self):
        target = clipper.ThumbnailTarget("h01", self.video, 0.0, 1.0, self.out, "original")
        scenery = scan_frame(90, level=100)
        runes = scan_frame(dict.fromkeys(range(120), 90), dict.fromkeys(range(120), 200))
        with mock.patch("clipper.subprocess.run", FakeFFmpeg(scan=scenery + runes)):
            found = [frame["overlay"] for frame in clipper.scan_thumbnail_frames(target, None)]
        self.assertEqual((found[0], found[1] > 0.05), (0, True))

    def test_a_one_second_search_still_fills_two_rounds(self):
        order, cmd = self.rank(*(scan_frame(20 + i) for i in range(30)))
        self.assertEqual((len(order), len(set(order))), (30, 30))
        graph = cmd[cmd.index("-filter_complex") + 1]
        self.assertTrue(graph.startswith("fps=30:") and "framestep=1," in graph, graph)

    def test_long_ranges_are_sampled_thinly_with_the_right_times(self):
        order, cmd = self.rank(*(scan_frame(20 + i % 7) for i in range(36)), end=610.0)
        self.assertIn("framestep=20,", cmd[cmd.index("-filter_complex") + 1])
        self.assertEqual(sorted(order), [i * 20 for i in range(36)])

    def test_every_part_of_the_range_is_covered_and_black_frames_are_not(self):
        scores = [10.0 if i < 12 else 1.0 for i in range(120)]
        chosen = clipper.spread_thumbnail_frames(scores)
        self.assertEqual((len(chosen), {i // 10 for i in chosen[:12]}), (36, set(range(12))))
        chosen = clipper.spread_thumbnail_frames(scores[:60] + [None] * 60)
        self.assertEqual((len(chosen), max(chosen) < 60), (36, True))
        self.assertEqual(clipper.spread_thumbnail_frames([None] * 50), [])

    def test_thumb_style_requires_find_thumbnails(self):
        err = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["clipper.py", str(self.video), "--clips", "0-5", "--thumb-style", "cinematic"]),
            contextlib.redirect_stderr(err),
            self.assertRaises(SystemExit) as cm,
        ):
            clipper.main()
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("--thumb-style", err.getvalue())

    def test_ranges_and_bad_input(self):
        code, out, *_ = self.cli("--find-thumbnails", f"{self.video}@01:00-01:02", "--output-dir", self.tmp / "o", "--dry-run")
        target = json.loads(out)[0]
        self.assertEqual((code, target["clip_id"], target["folder"]), (0, "t01m00s", str(self.tmp / "o" / "07")))

        vertical = self.make_source("x/vertical/01_9x16-crop.mp4")
        for args, message in (
            (["--find-thumbnails", vertical], "already cropped"),
            (["--find-thumbnails", self.tmp / "gone.mp4"], "Not found"),
            (["--find-thumbnails", self.report, "--pick", "v02-01"], "without --pick first"),
        ):
            code, _, err, _ = self.cli(*args)
            self.assertEqual(code, 1, args)
            self.assertIn(message, err)
        for changes, message in (
            ({"exported_clips": []}, "no exported clips"),
            ({"mode": "merge"}, "Pass the merged file"),
            ({"input_video": "/gone.mp4"}, "Pass its current path"),
        ):
            self.write_report(**changes)
            code, _, err, _ = self.find()
            self.assertEqual((code, message in err), (1, True), err)


class MergeAndSetupTests(ClipperTestCase):
    def test_mixed_resolutions_are_fitted_only_when_needed(self):
        other = self.make_source("raw/08.mp4")
        args = ("--merge", self.video, other, "--out-folder", self.tmp / "out")
        self.assertFalse(any("-vf" in cmd for cmd in self.cli(*args, "--accurate")[3].commands))

        mixed = {"08.mp4": "1280x720"}
        ffmpeg = self.cli(*args, "--accurate", ffmpeg=FakeFFmpeg(dims=mixed))[3]
        encodes = [cmd for cmd in ffmpeg.commands if "-vf" in cmd]
        self.assertEqual(len(encodes), 2)
        self.assertTrue(all("scale=1920:1080" in cmd[cmd.index("-vf") + 1] for cmd in encodes))

        code, _, err, _ = self.cli(*args, ffmpeg=FakeFFmpeg(dims=mixed))
        self.assertEqual(code, 1)
        self.assertIn("Add --accurate", err)

    def test_missing_ffmpeg_is_a_readable_error(self):
        self.patch("shutil.which", return_value=None)
        code, _, err, _ = self.cli(self.video, "--clips", "0-5")
        self.assertEqual(code, 1)
        self.assertIn("ffmpeg and ffprobe not found on PATH", err)


if __name__ == "__main__":
    unittest.main()
