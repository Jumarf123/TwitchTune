"""Small PCM spectrum analyser and a themed, audio-driven display."""
import array
from functools import lru_cache
import math
import time
from PySide6.QtCore import QTimer, QRectF, QSize, Signal, Qt
from PySide6.QtGui import QPainter, QPen, QFont, QLinearGradient
from PySide6.QtWidgets import QWidget, QSizePolicy
from PySide6.QtMultimedia import QAudioFormat
from visuals import Themed

BANDS = 28
WINDOW_FRAMES = 4096
PCM_FORMATS = {QAudioFormat.UInt8: ('B', 128, 128), QAudioFormat.Int16: ('h', 0, 32768),
               QAudioFormat.Int32: ('i', 0, 2147483648), QAudioFormat.Float: ('f', 0, 1)}


@lru_cache(maxsize=8)
def fft_layout(n):
    order = [0]
    j = 0
    for _ in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        order.append(j)
    window = [(.5 - .5 * math.cos(2 * math.pi * i / (n - 1))) for i in order]
    stages = []
    width = 2
    while width <= n:
        angle = -2 * math.pi / width
        stages.append((width, [complex(math.cos(k * angle), math.sin(k * angle)) for k in range(width // 2)]))
        width *= 2
    return order, window, stages


@lru_cache(maxsize=32)
def band_bins(n, sample_rate):
    low, high = 28., min(18000, sample_rate / 2)
    if high <= low:
        return ()
    spacing = BANDS / math.log(high / low)
    return tuple((i, min(BANDS - 1, int(math.log(i * sample_rate / (n * low)) * spacing)))
                 for i in range(max(1, math.ceil(low * n / sample_rate)), min(n // 2, math.floor(high * n / sample_rate) + 1)))


def spectrum(data, sample_format, channels, sample_rate):
    """Measure logarithmic frequency bands across the most recent PCM frames."""
    if sample_format not in PCM_FORMATS or channels < 1 or sample_rate <= 0:
        return [0.] * BANDS
    kind, offset, scale = PCM_FORMATS[sample_format]
    samples = array.array(kind)
    frame_size = samples.itemsize * channels
    frames = min(WINDOW_FRAMES, len(data) // frame_size)
    if frames < 32:
        return [0.] * BANDS
    n = 1 << (frames.bit_length() - 1)
    end = len(data) // frame_size * frame_size
    samples.frombytes(bytes(data[end - n * frame_size:end]))
    order, window, stages = fft_layout(n)
    bins = band_bins(n, sample_rate)
    magnitudes = [0.] * BANDS
    for channel in range(channels):
        pcm = samples[channel::channels]
        if kind == 'f':
            pcm = [value if math.isfinite(value) else 0. for value in pcm]
        # Analyse channels independently to preserve opposing phases and bass
        # that is mixed into only one channel.
        center = sum(pcm) / n if pcm else offset
        if all(value == center for value in pcm):
            continue
        values = [(pcm[i] - center) / scale * weight for i, weight in zip(order, window)]
        for width, weights in stages:
            half = width // 2
            for start in range(0, n, width):
                for k, weight in enumerate(weights, start):
                    even = values[k]
                    odd = weight * values[k + half]
                    values[k], values[k + half] = even + odd, even - odd
        for index, band in bins:
            magnitudes[band] = max(magnitudes[band], abs(values[index]) * 4 / n)
    # Fixed -58..0 dB range preserves dynamics and stays at zero during silence.
    return [max(0., min(1., (20 * math.log10(max(1e-9, value)) + 58) / 58)) for value in magnitudes]


class AudioWaves(Themed, QWidget):
    levelsChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(0)
        self.setMaximumHeight(150)
        self.setAccessibleName('Спектр играющего трека')
        self.setToolTip('Волны реагируют на звук текущего трека')
        self.levels, self.target = [0.] * BANDS, [0.] * BANDS
        self.playing, self.last_buffer = False, 0.
        self.pcm = bytearray()
        self.pcm_format = None
        self.new_buffer = False
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)

    def sizeHint(self):
        return QSize(230, 110)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def set_playing(self, playing):
        self.playing = playing
        self.target = [0.] * BANDS
        self.last_buffer = 0.
        self.pcm.clear()
        self.new_buffer = False
        self.timer.start()
        self.levelsChanged.emit()

    def reset(self, *_):
        self.target, self.levels = [0.] * BANDS, [0.] * BANDS
        self.last_buffer = 0.
        self.pcm.clear()
        self.new_buffer = False
        self.update()
        self.levelsChanged.emit()

    def receive_buffer(self, buffer):
        if not self.playing or not buffer.isValid():
            return
        fmt = buffer.format()
        capacity = WINDOW_FRAMES * fmt.bytesPerFrame()
        if capacity <= 0:
            return
        pcm_format = (fmt.sampleFormat(), fmt.channelCount(), fmt.sampleRate())
        if self.pcm_format != pcm_format:
            self.pcm.clear()
            self.pcm_format = pcm_format
        self.pcm.extend(buffer.constData()[-capacity:])
        if len(self.pcm) > capacity:
            del self.pcm[:-capacity]
        self.new_buffer = True
        self.last_buffer = time.monotonic()
        if not self.timer.isActive():
            self.timer.start()

    def tick(self):
        live = self.playing and time.monotonic() - self.last_buffer < .25
        if live and self.new_buffer:
            self.target = spectrum(self.pcm, *self.pcm_format)
            self.new_buffer = False
        for i in range(BANDS):
            target = self.target[i] if live else 0.
            self.levels[i] += (target - self.levels[i]) * (.88 if target > self.levels[i] else .44)
        if max(self.levels) < .002 and not live:
            self.levels = [0.] * BANDS
            self.timer.stop()
        self.update()
        self.levelsChanged.emit()

    def paintEvent(self, event):
        if self.height() < 20:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setBrush(self.ink('#090e02'))
        p.setPen(QPen(self.ink('#38471a'), 1))
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 7, 7)
        top = 26 if h >= 65 else 8
        if h >= 65:
            p.setFont(QFont('Consolas', 7))
            p.setPen(self.ink('#8c9c70'))
            p.drawText(QRectF(10, 5, w - 20, 16), Qt.AlignVCenter, 'AUDIO / LIVE' if self.playing else 'AUDIO / STANDBY')
        bar_width = (w - 20) / BANDS
        available = max(2, h - top - 10)
        gradient = QLinearGradient(0, top, 0, h - 8)
        gradient.setColorAt(0, self.ink('#c6f52b'))
        gradient.setColorAt(1, self.ink('#354b17'))
        for i, level in enumerate(self.levels):
            height = max(2., available * level)
            p.fillRect(QRectF(10 + i * bar_width, h - 9 - height, max(2, bar_width - 2), height), gradient)
        p.setPen(QPen(self.ink('#090e02'), 1))
        for y in range(top, h - 9, 4):
            p.drawLine(9, y, w - 9, y)
