import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from audio_normalization import AudioNormalizer, measure_loudness, source_stamp


@unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg is required for audio fixtures')
class AudioNormalizationTests(unittest.TestCase):
    def fixture(self, folder, name, signal):
        path = folder / (name + '.wav')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        f"aevalsrc='{signal}':s=48000:d=5", '-c:a', 'pcm_f32le', str(path)],
                       check=True, timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return path

    def test_measured_gain_matches_levels_and_limiter_caps_transient(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            normalizer = AudioNormalizer(folder / 'cache')
            quiet = self.fixture(folder, 'quiet', '.12*sin(2*PI*1000*t)')
            loud = self.fixture(folder, 'loud', '.58*sin(2*PI*1000*t)')
            transient = self.fixture(folder, 'transient',
                '.06*sin(2*PI*1000*t)+if(between(mod(t,1),.4,.406),.88*sin(2*PI*6500*t),0)')
            original = hashlib.sha256(quiet.read_bytes()).digest()
            self.assertGreater(measure_loudness(loud)[0] - measure_loudness(quiet)[0], 10)
            for source in (quiet, loud):
                stamp = source_stamp(source)
                output = normalizer.prepare(stamp, lambda: False)
                level, peak = measure_loudness(output)
                self.assertAlmostEqual(level, -16, delta=.6)
                self.assertLess(peak, -2)
                self.assertEqual(output, normalizer.prepare(stamp, lambda: False))
            output = normalizer.prepare(source_stamp(transient), lambda: False)
            _, peak = measure_loudness(output)
            self.assertLessEqual(peak, -2)
            self.assertGreater(peak, -4)
            self.assertEqual(hashlib.sha256(quiet.read_bytes()).digest(), original)
