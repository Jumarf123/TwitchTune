"""Render a cached playback copy with measured gain and a look-ahead limiter."""
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

TARGET_LUFS = -16
PEAK_LIMIT_DB = -2.5
MAX_CACHE_BYTES = 1536 * 1024 * 1024
CACHE_VERSION = 'lufs16-lookahead-v1'
STEREO = 'aformat=channel_layouts=stereo'


class AudioPreparationError(ValueError):
    pass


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
    output = ffmpeg(source, ['-af', f'{STEREO},loudnorm=I={TARGET_LUFS}:TP=-2:print_format=json',
                             '-f', 'null', '-'], cancelled)
    try:
        stats = json.loads(re.findall(r'\{\s*"input_i".*?\}', output, flags=re.S)[-1])
        return float(stats['input_i']), float(stats['input_tp'])
    except (IndexError, KeyError, ValueError, TypeError) as exc:
        raise AudioPreparationError('Не удалось измерить громкость записи.') from exc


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
        target = self.destination(stamp)
        if self.cached(stamp):
            return target
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.directory / (uuid4().hex + '.part.flac')
        try:
            loudness, _ = measure_loudness(source, cancelled)
            gain = min(9., TARGET_LUFS - loudness) if math.isfinite(loudness) else 0.
            ceiling = 10 ** (PEAK_LIMIT_DB / 20)
            filters = (f'{STEREO},volume={gain:.4f}dB,aresample=192000,'
                       f'alimiter=limit={ceiling:.8f}:attack=5:release=75:level=0:latency=1,aresample=48000')
            ffmpeg(source, ['-af', filters, '-c:a', 'flac', '-sample_fmt', 's16',
                            '-map_metadata', '-1', '-y', str(temporary)], cancelled)
            if cancelled() or source_stamp(source) != stamp:
                raise AudioPreparationError('Исходная запись изменилась во время подготовки.')
            if not temporary.stat().st_size:
                raise AudioPreparationError('Обработанная запись пуста.')
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        self.prune(target, in_use)
        return target

    def cached(self, stamp):
        target = self.destination(stamp)
        try:
            if not target.is_file() or not target.stat().st_size:
                return None
        except OSError:
            return None
        try:
            target.touch()
        except OSError:
            pass
        return target

    def prune(self, target, in_use):
        files = []
        for path in self.directory.glob('*.flac'):
            try:
                if path.name.endswith('.part.flac'):
                    if time.time() - path.stat().st_mtime > 3600:
                        path.unlink(missing_ok=True)
                else:
                    stat = path.stat()
                    files.append((stat.st_mtime_ns, stat.st_size, path))
            except OSError:
                continue
        total = sum(size for _, size, _ in files)
        for _, size, path in sorted(files):
            if total <= MAX_CACHE_BYTES:
                break
            if path == target or path == in_use:
                continue
            try:
                path.unlink()
                total -= size
            except OSError:
                continue
