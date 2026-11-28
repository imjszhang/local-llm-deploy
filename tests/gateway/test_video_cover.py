"""Exercise cover generation and reuse with a real media file."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_llm_deploy.gateway.video import first_frame


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg required')
class CoverTests(unittest.TestCase):
    def test_generate_cache_and_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'video.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=c=red:s=64x64:d=0.1', str(source)], check=True)
            cover = first_frame(source)
            self.assertTrue(cover.read_bytes().startswith(b'\xff\xd8'))
            with patch('local_llm_deploy.gateway.video.subprocess.run') as run:
                self.assertEqual(first_frame(source), cover)
                run.assert_not_called()
            source.touch()
            self.assertEqual(first_frame(source), cover)
            self.assertGreaterEqual(cover.stat().st_mtime_ns, source.stat().st_mtime_ns)

    def test_invalid_media_leaves_no_partial_cover(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'broken.mp4'
            source.write_bytes(b'invalid video')
            self.assertIsNone(first_frame(source))
            self.assertEqual(list(Path(directory).iterdir()), [source])
