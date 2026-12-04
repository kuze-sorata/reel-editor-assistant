import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reel_editor import cli
from reel_editor.config import SubtitleStyle, load_config
from reel_editor.media import MediaInfo
from reel_editor.transcribe import TranscriptionResult, WordTiming


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "clip.mp4"
        self.video.write_bytes(b"")
        self.out = self.root / "outputs"
        self.clip = self.out / "clip"
        result = TranscriptionResult("hello", [WordTiming("hello", 0.0, 1.0)], [])
        probe = mock.patch.object(cli, "probe_media", return_value=MediaInfo(5.0, None, None))
        transcribe = mock.patch.object(cli, "transcribe", return_value=result)
        probe.start()
        self.transcribe = transcribe.start()
        self.addCleanup(mock.patch.stopall)

    def run_cli(self, *args):
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            code = cli.main([str(arg) for arg in args])
        return code, stderr.getvalue()

    def process(self, *extra):
        return self.run_cli("process", self.video, "--output-dir", self.out, "--no-cut", "--skip-subtitled-video", *extra)

    def test_process_refuses_to_replace_existing_outputs(self):
        self.assertEqual(self.process()[0], 0)
        (self.clip / "subtitles_en.txt").write_text("Edited line\n", encoding="utf-8")
        code, stderr = self.process()
        self.assertEqual(code, 1)
        self.assertIn("--overwrite", stderr)
        self.assertEqual(self.transcribe.call_count, 1)
        self.assertEqual((self.clip / "subtitles_en.txt").read_text(encoding="utf-8"), "Edited line\n")

    def test_overwrite_keeps_edited_english_lines(self):
        self.process()
        (self.clip / "subtitles_en.txt").write_text("# note\nEdited line\n", encoding="utf-8")
        self.assertEqual(self.process("--overwrite")[0], 0)
        self.assertIn("Edited line", (self.clip / "subtitles_en.txt").read_text(encoding="utf-8"))
        self.assertIn("Edited line", (self.clip / "metadata" / "subtitles_en.srt").read_text(encoding="utf-8"))

    def test_transcript_file_keeps_word_timings(self):
        self.process("--transcript-only")
        corrected = self.root / "corrected.txt"
        corrected.write_text("corrected", encoding="utf-8")
        self.assertEqual(self.process("--transcript-file", corrected, "--overwrite")[0], 0)
        data = json.loads((self.clip / "metadata" / "transcript_ja.json").read_text(encoding="utf-8"))
        self.assertEqual(data["text"], "corrected")
        self.assertEqual(len(data["words"]), 1)

    def test_make_srt_warns_on_line_count_mismatch(self):
        timed = self.root / "draft.srt"
        timed.write_text("1\n00:00:00,000 --> 00:00:01,000\ndraft\n", encoding="utf-8")
        text = self.root / "subtitles_ja.txt"
        text.write_text("one\ntwo\n", encoding="utf-8")
        code, stderr = self.run_cli("make-srt", text, "--timed-srt", timed, "--output", self.root / "o.srt",
                                    "--plan-output", self.root / "p.json")
        self.assertEqual(code, 0)
        self.assertIn("2 text lines for 1 timed cues", stderr)

    def test_validate_srt_picks_thresholds_from_file_name(self):
        body = "1\n00:00:00,000 --> 00:00:00,800\nhi\n"
        for name, warns in (("subtitles_ja.srt", False), ("subtitles_en.srt", True)):
            path = self.root / name
            path.write_text(body, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                cli.main(["validate-srt", str(path)])
            self.assertEqual("warning" in stdout.getvalue(), warns, name)

    def test_default_style_matches_example_config(self):
        example = Path(__file__).resolve().parents[1] / "config.example.toml"
        self.assertEqual(load_config(example).subtitle_style, SubtitleStyle())


if __name__ == "__main__":
    unittest.main()
