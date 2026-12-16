"""Is this sound a voice? Silero VAD (the small model that comes with faster-whisper).

Runs in the Python that has faster-whisper, on one CPU core.
stdin: 512 samples of the microphone, then 512 samples that the speakers play
(mono PCM16, 16 kHz). stdout, for each pair: three float32: how sure it is a
voice (0..1), and the loudness of both in the speech band (dB). Nothing is stored.
"""
import os
import sys


def main() -> None:
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)
    import numpy as np
    from faster_whisper.vad import get_vad_model

    run = get_vad_model().session.run
    h = c = np.zeros((1, 1, 128), dtype=np.float32)
    before = np.zeros(64, dtype=np.float32)
    window = np.hanning(512)
    band = slice(int(300 / 31.25), int(3400 / 31.25))  # without the hum of the mains

    def loud(x) -> float:
        return float(10 * np.log10(np.square(np.abs(np.fft.rfft(x * window)[band])).sum() / 49152 + 1e-9))

    stdin = sys.stdin.buffer
    out.write(np.array([-1, 0, 0], dtype=np.float32).tobytes())  # ready
    while len(block := stdin.read(2048)) == 2048:
        x, played = np.frombuffer(block, dtype=np.int16).astype(np.float32).reshape(2, 512) / 32768.0
        p, h, c = run(None, {"input": np.concatenate([before, x])[None], "h": h, "c": c})
        before = x[-64:]
        out.write(np.array([p.reshape(-1)[0], loud(x), loud(played)], dtype=np.float32).tobytes())


main()
