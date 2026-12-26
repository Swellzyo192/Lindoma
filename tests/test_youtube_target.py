"""YouTube input normalization performs no I/O."""

import unittest

from lindoma.chat.youtube_target import youtube_video_id


class TestYoutubeTarget(unittest.TestCase):
    def test_valid(self):
        target = "aB0_-deFgH9"
        for value in (
            target,
            f"youtu.be/{target}?si=X",
            f"https://youtube.com/watch?v={target}&t=20",
            f"https://m.youtube.com/live/{target}#fragment",
            f"http://www.youtube.com/embed/{target}",
        ):
            with self.subTest(value=value):
                self.assertEqual(youtube_video_id(value), target)

    def test_invalid(self):
        for value in (
            "",
            "user",
            "https://not-youtube.org/watch?v=aB0_-deFgH9",
            "https://youtu.be@bad.host/aB0_-deFgH9",
            "https://youtube.com/@channel/live",
            "file://youtube.com/watch?v=aB0_-deFgH9",
            "https://[bad",
            "x" * 2049,
            "https://youtube.com/watch?v=aB0_-deFgH9&v=bB0_-deFgH9",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                youtube_video_id(value)
