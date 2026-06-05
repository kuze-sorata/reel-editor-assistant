import unittest

from reel_editor.transcribe import WordTiming, build_speech_segments


class TranscribeTests(unittest.TestCase):
    def test_build_speech_segments_splits_on_gap(self):
        segments = build_speech_segments(
            [
                WordTiming("今日は", 0.0, 0.4),
                WordTiming("いい", 0.5, 0.8),
                WordTiming("天気", 1.7, 2.0),
            ],
            max_gap_seconds=0.7,
        )
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0].text, "今日はいい")
        self.assertEqual(segments[0].start, 0.0)
        self.assertEqual(segments[0].end, 0.8)
        self.assertEqual(segments[1].text, "天気")


if __name__ == "__main__":
    unittest.main()
