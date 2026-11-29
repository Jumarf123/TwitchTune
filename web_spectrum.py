"""Latest PCM spectrum frame shared with HTTP streaming threads."""
import json
from threading import Condition


class SpectrumFeed:
    def __init__(self, bands):
        self.condition = Condition()
        self.version = 0
        self.levels = (0.0,) * bands
        self.event = self.encode(self.levels)
        self.closed = False

    @staticmethod
    def encode(levels):
        return b'data: ' + json.dumps(levels, separators=(',', ':')).encode('ascii') + b'\n\n'

    def publish(self, levels):
        rounded = tuple(round(level, 3) for level in levels)
        with self.condition:
            if self.closed or rounded == self.levels:
                return
            self.levels = rounded
            self.event = self.encode(rounded)
            self.version += 1
            self.condition.notify_all()

    def next_event(self, last_version, timeout=8):
        with self.condition:
            self.condition.wait_for(lambda: self.closed or self.version != last_version, timeout)
            if self.closed:
                return None
            return self.version, self.event if self.version != last_version else b': keepalive\n\n'

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
