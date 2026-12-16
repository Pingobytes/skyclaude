"""Test only: spoken sentences mixed into the live noise of the real microphone.

usage: noise.py FOLDER [dB of the voice ...]   FOLDER has 16 kHz WAV files. The
sound of the microphone stays in memory. Nothing is clicked or opened.
"""
import array, asyncio, math, os, sys, time
from pathlib import Path
from types import SimpleNamespace

from skyclaude.audio import make_stt, mic_chunks, read_wav
from skyclaude.audio.speech import CHUNK_MS, SpeechDetector
from skyclaude.config import load_config
from skyclaude import sky
from skyclaude.instant import InstantLane


def samples(b): a = array.array("h"); a.frombytes(b); return a


async def main(folder, levels):
    noise = bytearray()
    async for pcm, _ in mic_chunks(chunk_ms=CHUNK_MS):
        noise += pcm
        if len(noise) > 32000 * 9: break
    noise = samples(bytes(noise[32000:]))  # without the click at the start
    print(f"noise {10 * math.log10(sum(x * x for x in noise) / len(noise) / 32768**2):.1f} dB")
    stt = make_stt(load_config(None).stt, None); await stt.start()
    for detector in (None, await SpeechDetector().start()):
        for db in levels:
            for f in sorted(Path(folder).expanduser().glob("*.wav")):
                v = samples(read_wav(f)[0]); rms = math.sqrt(sum(x * x for x in v) / len(v))
                gain = 32768 * 10 ** (db / 20) / rms
                n = len(v) + 16000 * 4
                mix = array.array("h", (max(-32768, min(32767, int(noise[i % len(noise)] + (v[i - 16000] * gain if 0 <= i - 16000 < len(v) else 0)))) for i in range(n)))
                b, ended, log = mix.tobytes(), 1 + len(v) / 16000, []
                t0 = None
                async def chunks():
                    nonlocal t0; t0 = time.monotonic()
                    for i in range(0, len(b) - 1023, 1024):
                        await asyncio.sleep(max(0, t0 + i / 32000 - time.monotonic())); yield b[i:i + 1024], 16000
                async def instant(step, asked): log.append(f"{step.command.raw} {time.monotonic() - t0 - ended:+.2f}s"); return step.command.raw
                def plan(text, done, hold=None): log.append(f"Claude<{text}>")
                s = SimpleNamespace(instant=instant, plan=plan, cancel=lambda: None, out=lambda m: log.append(m[:70]), busy=False, active_at=-1e9, eyes=None,
                                    note=lambda *a: None, stop_task=lambda: log.append("stop"), lane=LANE, ring=SimpleNamespace(newest=lambda: SimpleNamespace(width=1280, height=720)))
                ear = sky.Listener(s, stt); ear.detector = detector
                await ear.run(chunks())
                print("NEW" if detector else "loudness", db, f.stem, "|", "; ".join(log) or "-", "| named" if ear.named_at > 0 else "", flush=True)
    await detector.aclose(); await stt.aclose()

LANE = InstantLane()
os.environ.setdefault("SKYCLAUDE_WHISPER_PROMPT", sky.VOICE_PROMPT)
asyncio.run(main(sys.argv[1], [float(x) for x in sys.argv[2:]] or [-22.0, -28.0]))
