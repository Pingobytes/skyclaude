"""What the speakers play now, as mono PCM16 at 16 kHz on stdout. Only its loudness is used, nothing is stored."""
import os
import sys
import threading
import warnings

import numpy as np
import soundcard


def main() -> None:
    warnings.simplefilter("ignore")

    def parent() -> None:
        sys.stdin.buffer.read()
        os._exit(0)

    threading.Thread(target=parent, daemon=True).start()
    speaker = soundcard.default_speaker()
    with soundcard.get_microphone(str(speaker.id), include_loopback=True).recorder(samplerate=16000, channels=1, blocksize=512) as source:
        while True:
            pcm = np.clip(source.record(numframes=512)[:, 0] * 32767, -32768, 32767).astype("<i2")
            os.write(1, pcm.tobytes())


main()
