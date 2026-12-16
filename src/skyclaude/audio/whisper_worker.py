"""Local speech-to-text worker. Runs in the Python that has faster-whisper.

stdin: a JSON line {"bytes": N}, then N bytes of mono PCM16 at 16 kHz.
stdout: a JSON line {"text": "..."} or {"error": "..."}. First line: {"ready": device}.
Uses only models already on disk. Nothing is sent anywhere.
"""
import json
import os
import sys
import threading
import time

SHORT_S = 15  # the model always looks at 30 s; half of it gives the same words three times faster


def window(seconds: int) -> None:
    """How much sound the encoder looks at from now on."""
    import faster_whisper.transcribe as t

    if not hasattr(window, "full"):
        window.full = t.pad_or_trim
    t.pad_or_trim = window.full if seconds >= 30 else lambda a, length=3000, **kw: window.full(a, min(length, seconds * 100), **kw)


def repeats(text: str) -> bool:
    """"Go back. Go back.": a short window sometimes says the same again."""
    words = "".join(c if c.isalnum() else " " for c in text.lower()).split()
    return any(words[-n:] == words[-2 * n:-n] for n in range(1, len(words) // 2 + 1))


BACKUP = "Systran/faster-whisper-small"  # on the processor: 0.2 s, a little less exact
SLOW_S, SLOW_TIMES, PAUSE_S = 0.4, 2, 60.0


class Ears:
    """The large model on the graphics card. If a game or another model fills
    the card, the small model on the processor answers for a minute."""

    def __init__(self, load, clock=time.monotonic):
        self.load, self.clock = load, clock  # load(backup) -> model
        self.main, self.backup = load(False), None
        self.slow, self.until = 0, float("-inf")
        self.lock = threading.Lock()

    def _backup(self):
        with self.lock:
            if self.backup is None:
                self.backup = self.load(True)
            return self.backup

    def text(self, ask) -> str:
        """ask(model) -> text"""
        if self.clock() < self.until and self.backup is not None:
            return ask(self.backup)
        began = self.clock()
        try:
            text = ask(self.main)
        except Exception:
            spare = self._backup()
            if spare is None:
                raise
            self.until = self.clock() + PAUSE_S
            return ask(spare)
        self.slow = self.slow + 1 if self.clock() - began > SLOW_S else 0
        if self.slow >= SLOW_TIMES:
            self.slow, self.until = 0, self.clock() + PAUSE_S
            threading.Thread(target=self._backup, daemon=True).start()  # the next words do not wait for it
        return text


def main(model_name: str) -> None:
    out = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)  # library chatter must not reach the protocol
    import numpy as np
    from faster_whisper import WhisperModel

    device, error = "", ""

    def load(backup: bool):
        nonlocal device, error
        if backup:
            try:
                return WhisperModel(BACKUP, device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True) if device == "cuda" else None
            except Exception:
                return None  # it is not on this disk
        for device, compute in (("cuda", "int8_float16"), ("cpu", "int8")):
            try:
                model = WhisperModel(model_name, device=device, compute_type=compute, local_files_only=True)
                list(model.transcribe(np.zeros(16000, dtype=np.float32), language="en")[0])  # loads the GPU kernels
                return model
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
        return None

    ears = Ears(load)
    if ears.main is None:
        out.write(json.dumps({"error": error[:300]}) + "\n")
        return
    out.write(json.dumps({"ready": device}) + "\n")
    # A short noisy sentence is easily taken for another language: use the one of this desktop.
    language = os.environ.get("SKYCLAUDE_WHISPER_LANGUAGE") or (os.environ.get("LANG") or "")[:2].lower()
    language = None if language == "auto" or language not in ears.main.supported_languages else language
    stdin = sys.stdin.buffer
    while header := stdin.readline():
        pcm = stdin.read(json.loads(header)["bytes"])
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0

        def words(model, seconds: int) -> str:
            try:
                window(seconds)
            except (ImportError, AttributeError):
                pass  # another version of faster-whisper: the normal speed
            segments, _ = model.transcribe(audio, language=language, beam_size=1, vad_filter=True, condition_on_previous_text=False,
                                           initial_prompt=os.environ.get("SKYCLAUDE_WHISPER_PROMPT") or None,
                                           max_new_tokens=100 if seconds < 30 else None)
            return " ".join(s.text.strip() for s in segments).strip()

        def ask(model) -> str:
            short = len(audio) < (SHORT_S - 3) * 16000
            text = words(model, SHORT_S if short else 30)
            return words(model, 30) if short and repeats(text) else text

        try:
            reply = {"text": ears.text(ask)}
        except Exception as exc:
            reply = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        out.write(json.dumps(reply) + "\n")


if __name__ == "__main__":
    main(sys.argv[1])
