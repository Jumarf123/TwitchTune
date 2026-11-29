import hashlib
import math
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

    def playback_levels(self, audio):
        gain_db = 20 * math.log10(audio.output_gain)
        return tuple(value + gain_db for value in measure_loudness(audio.path))

    def test_measured_gain_matches_levels_and_limiter_caps_transient(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            normalizer = AudioNormalizer(folder / 'cache')
            quiet = self.fixture(folder, 'quiet', '.12*sin(2*PI*1000*t)')
            loud = self.fixture(folder, 'loud', '.58*sin(2*PI*1000*t)')
            transient = self.fixture(folder, 'transient',
                'if(between(mod(t,1),.4,.402),.98*sin(2*PI*6500*t),.18*sin(2*PI*1000*t))')
            original = hashlib.sha256(quiet.read_bytes()).digest()
            self.assertGreater(measure_loudness(loud)[0] - measure_loudness(quiet)[0], 10)
            for source in (quiet, loud):
                stamp = source_stamp(source)
                output = normalizer.prepare(stamp, lambda: False)
                level, peak = self.playback_levels(output)
                self.assertAlmostEqual(level, -16, delta=.6)
                self.assertLess(peak, -2)
                self.assertEqual(output, AudioNormalizer(folder / 'cache').cached(stamp))
            self.assertEqual(output.path, loud)
            self.assertLess(output.output_gain, 1.)
            output = normalizer.prepare(source_stamp(transient), lambda: False)
            self.assertNotEqual(output.path, transient)
            _, peak = self.playback_levels(output)
            self.assertLessEqual(peak, -2)
            self.assertGreater(peak, -4)
            self.assertEqual(hashlib.sha256(quiet.read_bytes()).digest(), original)

    def test_quiet_audio_with_loud_peaks_keeps_its_original_level(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            track = self.fixture(folder, 'quiet-with-peaks',
                'if(between(mod(t,1),.4,.404),.98*sin(2*PI*6500*t),.035*sin(2*PI*1000*t))')
            level, peak = measure_loudness(track)
            self.assertLess(level, -16)
            self.assertGreater(peak, -2.5)
            normalizer = AudioNormalizer(folder / 'cache')
            stamp = source_stamp(track)
            audio = normalizer.prepare(stamp, lambda: False)
            self.assertEqual(audio.path, track)
            self.assertEqual(audio.output_gain, 1.)
            self.assertEqual(normalizer.cached(stamp), audio)
