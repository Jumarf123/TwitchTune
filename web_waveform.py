"""Read a bounded preview of audio peaks for the seek control."""
from array import array
from pathlib import Path
import subprocess
import sys

from limits import MAX_TRACK_SECONDS

BAR_COUNT = 144


def peaks_from_pcm(pcm, bars=BAR_COUNT):
    samples = array('h')
    samples.frombytes(pcm[:len(pcm) // 2 * 2])
    if sys.byteorder != 'little':
        samples.byteswap()
    if not samples:
        return []
    peaks = []
    for index in range(bars):
        start = index * len(samples) // bars
        end = (index + 1) * len(samples) // bars
        segment = samples[start:max(start + 1, end)]
        peaks.append(max(abs(min(segment)), abs(max(segment))))
    loudest = max(peaks) or 1
    return [round((peak / loudest) ** .6, 3) for peak in peaks]


def read_peaks(path):
    source = Path(path)
    if not source.is_file():
        return []
    try:
        result = subprocess.run(
            ['ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe',
             '-i', str(source), '-t', str(MAX_TRACK_SECONDS), '-vn', '-sn', '-dn',
             '-ac', '1', '-ar', '2000', '-f', 's16le', 'pipe:1'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=22,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return peaks_from_pcm(result.stdout) if result.returncode == 0 else []
