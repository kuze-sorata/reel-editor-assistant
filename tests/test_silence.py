import unittest

from reel_editor.config import SilenceConfig
from reel_editor.silence import TimeRange, build_cut_plan, invert_ranges, output_timeline


class SilenceTests(unittest.TestCase):
    def test_invert_ranges_builds_keep_segments(self):
        keeps = invert_ranges([TimeRange(1.0, 2.0), TimeRange(4.0, 5.0)], 6.0)
        self.assertEqual(keeps, [TimeRange(0.0, 1.0), TimeRange(2.0, 4.0), TimeRange(5.0, 6.0)])

    def test_build_cut_plan_applies_padding(self):
        config = SilenceConfig(min_duration_ms=500, padding_before_ms=100, padding_after_ms=200)
        plan = build_cut_plan(
            "clip.mov",  # type: ignore[arg-type]
            duration=5.0,
            detected_silences=[TimeRange(1.0, 2.0)],
            config=config,
        )
        self.assertEqual(plan.cuts, [TimeRange(1.1, 1.8)])
        self.assertEqual(plan.keeps, [TimeRange(0.0, 1.1), TimeRange(1.8, 5.0)])
        self.assertAlmostEqual(plan.output_duration, 4.3)

    def test_output_timeline_uses_cut_video_time(self):
        config = SilenceConfig()
        plan = build_cut_plan(
            "clip.mov",  # type: ignore[arg-type]
            duration=5.0,
            detected_silences=[TimeRange(1.0, 2.0)],
            config=config,
        )
        self.assertEqual(output_timeline(plan), [TimeRange(0.0, plan.output_duration)])


if __name__ == "__main__":
    unittest.main()
