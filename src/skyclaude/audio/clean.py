"""Takes the rumble out of the microphone before anything listens to it.

A cheap microphone input can carry a rumble below 80 Hz that is louder than the voice. The speech model scales the sound
by its loudest part, so such a voice looks like a whisper to it: "search" became "such", and quiet sentences came back empty.
"""
from __future__ import annotations

import array
import math

CUT_HZ = 90.0


class HighPass:
    """Two filters in a row, for a stream of mono PCM16 blocks. About 0.2 ms for 32 ms of sound."""

    def __init__(self, rate: int, cut: float = CUT_HZ):
        w = 2 * math.pi * cut / rate
        alpha, c = math.sin(w) / math.sqrt(2), math.cos(w)
        a0 = 1 + alpha
        self.b, self.a1, self.a2 = (1 + c) / 2 / a0, -2 * c / a0, (1 - alpha) / a0
        self.rate, self.was = rate, [0.0] * 6  # x1 x2 y1 y2 (= the input of the second filter) z1 z2

    def __call__(self, pcm: bytes) -> bytes:
        s = array.array("h")
        s.frombytes(pcm[:len(pcm) // 2 * 2])
        b, a1, a2 = self.b, self.a1, self.a2
        x1, x2, y1, y2, z1, z2 = self.was
        for i, x in enumerate(s):
            y = b * (x - 2 * x1 + x2) - a1 * y1 - a2 * y2
            z = b * (y - 2 * y1 + y2) - a1 * z1 - a2 * z2
            x2, x1, y2, y1, z2, z1 = x1, x, y1, y, z1, z
            s[i] = 32767 if z > 32767 else -32768 if z < -32768 else round(z)
        self.was = [x1, x2, y1, y2, z1, z2]
        return s.tobytes()
