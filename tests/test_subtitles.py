import tempfile
import unittest
from pathlib import Path

from reel_editor.config import SubtitleStyle
from reel_editor.silence import TimeRange
from reel_editor.subtitles import (
    JAPANESE_TIMING,
    build_japanese_draft_plan_from_words,
    build_cues,
    build_plan_from_srt_times_and_text,
    build_subtitle_plan,
    build_subtitle_plan_from_timings,
    prepare_subtitle_lines,
    read_srt,
    read_subtitle_text,
    validate_srt_cues,
    write_review_markdown,
    write_srt,
    write_subtitle_text,
)
from reel_editor.transcribe import SpeechSegment
from reel_editor.transcribe import WordTiming


class SubtitleTests(unittest.TestCase):
    def test_build_cues_spreads_lines_over_keep_ranges(self):
        cues = build_cues(["One idea", "Another beat"], [TimeRange(0.0, 5.0)])
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].start, 0.0)
        self.assertLessEqual(cues[0].end, cues[1].start)

    def test_write_srt(self):
        cues = build_cues(["They just pick names."], [TimeRange(0.0, 2.0)])
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "subs.srt"
            write_srt(path, cues, SubtitleStyle())
            self.assertIn("00:00:00,000 --> 00:00:02,000", path.read_text(encoding="utf-8"))

    def test_write_srt_does_not_drop_words_when_text_is_long(self):
        cues = build_cues(["The one-dollar coin is bigger than the two-dollar coin."], [TimeRange(0.0, 3.0)])
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "subs.srt"
            write_srt(path, cues, SubtitleStyle(max_chars_per_line=24, max_lines=2))
            text = path.read_text(encoding="utf-8")
        self.assertIn("two-dollar coin", text)

    def test_write_srt_preserves_manual_two_line_cues(self):
        cues = build_cues(["Charizard value,\nMagikarp looks."], [TimeRange(0.0, 2.0)])
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "subs.srt"
            write_srt(path, cues, SubtitleStyle(max_chars_per_line=28, max_lines=2))
            text = path.read_text(encoding="utf-8")
        self.assertIn("Charizard value,\nMagikarp looks.", text)

    def test_validate_srt_cues_reports_overlap_and_long_lines(self):
        issues = validate_srt_cues(
            [
                build_cues(["First cue"], [TimeRange(0.0, 2.0)])[0],
                build_cues(["This subtitle line is much too long"], [TimeRange(1.8, 4.0)])[0],
            ],
            SubtitleStyle(max_chars_per_line=12, max_lines=2),
        )
        self.assertTrue(any(issue.severity == "error" for issue in issues))
        self.assertTrue(any("Line has" in issue.message for issue in issues))

    def test_subtitle_text_round_trip_skips_comments(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "subs.txt"
            path.write_text("# draft\nFirst line\n\nSecond line\n", encoding="utf-8")
            self.assertEqual(read_subtitle_text(path), ["First line", "Second line"])
            write_subtitle_text(path, ["Clean one", "Clean two"])
            self.assertEqual(read_subtitle_text(path), ["Clean one", "Clean two"])

    def test_write_review_markdown(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "review.md"
            write_review_markdown(path, transcript_ja="こんにちは", english_lines=["Hello there"])
            text = path.read_text(encoding="utf-8")
            self.assertIn("こんにちは", text)
            self.assertIn("1. Hello there", text)

    def test_subtitle_plan_holds_english_over_short_japanese_segments(self):
        plan = build_subtitle_plan(
            ["Today was honestly rough."],
            [
                SpeechSegment(0.0, 0.4, "今日は"),
                SpeechSegment(0.7, 1.0, "めっちゃ"),
                SpeechSegment(1.2, 1.8, "大変だった"),
            ],
            [TimeRange(0.0, 3.0)],
        )
        self.assertEqual(len(plan.cues), 1)
        self.assertEqual(plan.items[0].ja_text, "今日はめっちゃ大変だった")
        self.assertGreaterEqual(plan.cues[0].end - plan.cues[0].start, 1.8)
        self.assertGreater(plan.cues[0].end, 1.8)

    def test_subtitle_plan_uses_word_timings_when_segments_are_too_coarse(self):
        plan = build_subtitle_plan_from_timings(
            ["First", "Second", "Third"],
            [SpeechSegment(0.0, 9.0, "全部")],
            [
                WordTiming("一", 0.0, 0.5),
                WordTiming("二", 1.0, 1.5),
                WordTiming("三", 2.0, 2.5),
                WordTiming("四", 3.0, 3.5),
                WordTiming("五", 4.0, 4.5),
                WordTiming("六", 5.0, 5.5),
            ],
            [TimeRange(0.0, 6.0)],
        )
        self.assertEqual(len(plan.cues), 3)
        self.assertEqual(plan.cues[0].text, "First")
        self.assertLess(plan.cues[0].end, plan.cues[1].end)

    def test_japanese_profile_keeps_cues_close_to_speech(self):
        plan = build_subtitle_plan_from_timings(
            ["First part", "Second part"],
            [],
            [
                WordTiming("first", 0.0, 0.4),
                WordTiming("part", 0.4, 0.8),
                WordTiming("second", 0.9, 1.2),
                WordTiming("part", 1.2, 1.3),
            ],
            [TimeRange(0.0, 2.0)],
            JAPANESE_TIMING,
        )
        self.assertEqual(len(plan.cues), 2)
        self.assertLessEqual(plan.cues[0].end, 0.85)
        self.assertLessEqual(plan.cues[1].end - plan.cues[1].start, 0.6)

    def test_japanese_profile_aligns_words_to_line_lengths(self):
        plan = build_subtitle_plan_from_timings(
            ["tiny.", "much longer line"],
            [],
            [
                WordTiming("aa", 0.0, 0.2),
                WordTiming("bb", 0.2, 0.4),
                WordTiming("cc", 0.4, 0.6),
                WordTiming("dddd", 0.6, 0.8),
                WordTiming("eeee", 0.8, 1.0),
                WordTiming("ffff", 1.0, 1.2),
            ],
            [TimeRange(0.0, 1.5)],
            JAPANESE_TIMING,
        )
        self.assertEqual(plan.items[0].source_segment_indexes, [0, 1])
        self.assertEqual(plan.items[1].source_segment_indexes, [2, 3, 4, 5])

    def test_japanese_profile_ignores_punctuation_for_alignment(self):
        plan = build_subtitle_plan_from_timings(
            ["value is charizard,", "looks like magikarp."],
            [],
            [
                WordTiming("value", 0.0, 0.6),
                WordTiming("is", 0.6, 0.8),
                WordTiming("charizard", 0.8, 1.3),
                WordTiming("looks", 1.3, 1.8),
                WordTiming("like", 1.8, 2.0),
                WordTiming("magikarp", 2.0, 2.8),
            ],
            [TimeRange(0.0, 3.0)],
            JAPANESE_TIMING,
        )
        self.assertEqual(plan.items[0].source_segment_indexes, [0, 1, 2])

    def test_prepare_japanese_lines_splits_long_phrases(self):
        lines = prepare_subtitle_lines(["abcdefghijklmnopq"], profile="ja")
        self.assertEqual(lines, ["abcdefghijklmnop", "q"])

    def test_japanese_draft_plan_uses_google_word_times_as_source_of_truth(self):
        plan = build_japanese_draft_plan_from_words(
            [
                WordTiming("value", 0.0, 0.4),
                WordTiming("is", 0.4, 0.6),
                WordTiming("charizard", 0.6, 1.1),
                WordTiming("looks", 1.4, 1.8),
                WordTiming("like", 1.8, 2.0),
                WordTiming("magikarp", 2.0, 2.4),
            ],
            max_chars=14,
        )
        self.assertEqual([cue.text for cue in plan.cues], ["valueischarizard", "lookslikemagikarp"])
        self.assertEqual(plan.cues[0].start, 0.0)
        self.assertLess(plan.cues[0].end, plan.cues[1].start)

    def test_srt_text_replacement_preserves_timings(self):
        timed = [
            WordTiming("first", 0.0, 0.4),
            WordTiming("second", 0.8, 1.2),
        ]
        draft = build_japanese_draft_plan_from_words(timed, max_chars=5).cues
        plan = build_plan_from_srt_times_and_text(draft, ["Corrected first", "Corrected second"])
        self.assertEqual(plan.cues[0].start, draft[0].start)
        self.assertEqual(plan.cues[1].end, draft[1].end)
        self.assertEqual(plan.cues[0].text, "Corrected first")

    def test_read_srt_round_trip(self):
        cues = build_japanese_draft_plan_from_words([WordTiming("first", 0.0, 0.4)], max_chars=10).cues
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "draft.srt"
            write_srt(path, cues, SubtitleStyle())
            loaded = read_srt(path)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].start, 0.0)
        self.assertEqual(loaded[0].text, "first")


if __name__ == "__main__":
    unittest.main()
