"""Measure playback gain and render audio only when the player needs it."""
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

TARGET_LUFS = -16
PEAK_LIMIT_DB = -2.5
MAX_CACHE_BYTES = 1536 * 1024 * 1024
MAX_CACHE_ENTRIES = 256
CACHE_VERSION = 'lufs16-peak-safe-v2'
PEAK_HEADROOM_DB = 0.2


class AudioPreparationError(ValueError):
    pass


@dataclass(frozen=True)
class PlaybackAudio:
    path: Path
    output_gain: float = 1.0


def ffmpeg(source, options, cancelled):
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-nostats', '-loglevel', 'info',
            '-protocol_whitelist', 'file,pipe', '-i', str(source), '-map', '0:a:0',
            '-vn', '-sn', '-dn', *options]
    try:
        with subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            deadline = time.monotonic() + 300
            while True:
                if cancelled() or time.monotonic() >= deadline:
                    process.kill()
                    process.communicate()
                    raise AudioPreparationError('Подготовка звука прервана.')
                try:
                    _, output = process.communicate(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if process.returncode:
                raise AudioPreparationError('FFmpeg не смог обработать эту запись.')
    except OSError as exc:
        raise AudioPreparationError('Не удалось запустить FFmpeg для обработки звука.') from exc
    return output.decode('utf-8', errors='replace')


def measure_loudness(source, cancelled=lambda: False):
    output = ffmpeg(source, ['-af', 'ebur128=framelog=verbose:peak=true:dualmono=true', '-f', 'null', '-'],
                    cancelled)
    summary = output.rpartition('Summary:')[2]
    loudness = re.search(r'Integrated loudness:\s+I:\s+([-+.\d]+)\s+LUFS', summary)
    peak = re.search(r'True peak:\s+Peak:\s+([-+.\d]+|-inf)\s+dBFS', summary)
    if not loudness or not peak:
        raise AudioPreparationError('Не удалось измерить громкость записи.')
    return float(loudness[1]), float(peak[1])


def choose_gain(loudness, peak):
    safe_peak = PEAK_LIMIT_DB - PEAK_HEADROOM_DB
    if not math.isfinite(peak) or not math.isfinite(loudness) or loudness <= -70:
        return 0., False
    gain = TARGET_LUFS - loudness
    if gain >= 0:
        # High-crest-factor quiet audio keeps its original level when its
        # peaks leave no room for amplification.
        return min(9., gain, max(0., safe_peak - peak)), False
    return gain, peak + gain > safe_peak


def source_stamp(source):
    path = Path(source)
    stat = path.stat()
    return str(path.resolve()), stat.st_size, stat.st_mtime_ns


class AudioNormalizer:
    def __init__(self, directory):
        self.directory = Path(directory)

    def destination(self, stamp):
        key = hashlib.sha256(repr((CACHE_VERSION, stamp)).encode('utf-8')).hexdigest()
        return self.directory / (key + '.flac')

    def prepare(self, stamp, cancelled, in_use=None):
        source = Path(stamp[0])
        cached = self.cached(stamp)
        if cached:
            return cached
        loudness, peak = measure_loudness(source, cancelled)
        gain, limit = choose_gain(loudness, peak)
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.destination(stamp)
        if not limit and gain <= .05:
            output_gain = 10 ** (min(0., gain) / 20)
            target = target.with_suffix('.gain')
            temporary = self.directory / (uuid4().hex + '.part.gain')
            try:
                self.verify_source(stamp, cancelled)
                temporary.write_text(str(output_gain), encoding='ascii')
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            self.prune(target, in_use)
            return PlaybackAudio(source, output_gain)

        temporary = self.directory / (uuid4().hex + '.part.flac')
        try:
            filters = f'volume={gain:.4f}dB'
            if limit:
                ceiling = 10 ** (PEAK_LIMIT_DB / 20)
                filters += (f',aresample=192000,alimiter=limit={ceiling:.8f}:attack=5:'
                            'release=75:level=0:latency=1,aresample=48000')
            ffmpeg(source, ['-af', filters, '-c:a', 'flac', '-compression_level', '0', '-sample_fmt', 's32',
                            '-map_metadata', '-1', '-y', str(temporary)], cancelled)
            self.verify_source(stamp, cancelled)
            if not temporary.stat().st_size:
                raise AudioPreparationError('Обработанная запись пуста.')
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        self.prune(target, in_use)
        return PlaybackAudio(target)

    @staticmethod
    def verify_source(stamp, cancelled):
        if cancelled():
            raise AudioPreparationError('Подготовка звука прервана.')
        if source_stamp(stamp[0]) != stamp:
            raise AudioPreparationError('Исходная запись изменилась во время подготовки.')

    def cached(self, stamp):
        target = self.destination(stamp)
        try:
            if target.is_file() and target.stat().st_size:
                audio = PlaybackAudio(target)
            else:
                target = target.with_suffix('.gain')
                gain = float(target.read_text(encoding='ascii'))
                if not 0 < gain <= 1:
                    return None
                audio = PlaybackAudio(Path(stamp[0]), gain)
        except (OSError, ValueError):
            return None
        try:
            target.touch()
        except OSError:
            pass
        return audio

    def prune(self, target, in_use):
        files = []
        for path in self.directory.iterdir():
            if path.suffix not in ('.flac', '.gain'):
                continue
            try:
                if path.stem.endswith('.part'):
                    if time.time() - path.stat().st_mtime > 3600:
                        path.unlink(missing_ok=True)
                else:
                    stat = path.stat()
                    files.append((stat.st_mtime_ns, stat.st_size, path))
            except OSError:
                continue
        total = sum(size for _, size, _ in files)
        remaining = len(files)
        for _, size, path in sorted(files):
            if total <= MAX_CACHE_BYTES and remaining <= MAX_CACHE_ENTRIES:
                break
            if path == target or path == in_use:
                continue
            try:
                path.unlink()
                total -= size
                remaining -= 1
            except OSError:
                continue
