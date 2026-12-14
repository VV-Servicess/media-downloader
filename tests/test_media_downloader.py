import unittest

import media_downloader as app


class UrlAndFilenameTests(unittest.TestCase):
    def test_normalize_url_adds_https(self):
        self.assertEqual(
            app.normalize_url("example.com/video.mp4"),
            "https://example.com/video.mp4",
        )

    def test_normalize_url_rejects_non_web_scheme(self):
        with self.assertRaises(ValueError):
            app.normalize_url("file:///C:/video.mp4")

    def test_safe_filename_handles_reserved_name_and_invalid_characters(self):
        self.assertEqual(app.safe_filename('CON: demo?.mp4'), "CON_ demo_.mp4")

    def test_unique_path_returns_next_available_name(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "video.mp4").touch()
            self.assertEqual(app.unique_path(folder, "video.mp4").name, "video (1).mp4")
