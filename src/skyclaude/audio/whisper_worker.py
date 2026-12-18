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


def fitting(samples: int, on_processor: bool) -> int:
    """Seconds that the model looks at. On the processor each second costs 25 ms, so there it fits the sentence."""
    if samples >= (SHORT_S - 3) * 16000:
        return 30
    return min(SHORT_S, max(6, -(-samples // 16000) + 3)) if on_processor else SHORT_S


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
SLOW_S, SLOW_TIMES, PAUSE_S = 1.2, 3, 60.0


class Ears:
    """The large model on the graphics card. If a game or another model fills
    the card, the small model on the processor answers, and the card gets a new try each minute."""

    def __init__(self, load, clock=time.monotonic):
        self.load, self.clock = load, clock  # load(backup) -> model or None
        self.main, self.backup = load(False), None
        self.slow, self.until = 0, float("-inf")
        self.lock = threading.Lock()
        if self.main is None and self._backup() is not None:
            self.until = clock() + PAUSE_S

    def _backup(self):
        with self.lock:
            if self.backup is None:
                self.backup = self.load(True)
            return self.backup

    def _again(self) -> None:
        self.main = self.main or self.load(False)

    def text(self, ask) -> str:
        """ask(model) -> text"""
        if self.backup is not None and self.clock() >= self.until and self.main is None:
            self.until = self.clock() + PAUSE_S
            threading.Thread(target=self._again, daemon=True).start()  # takes seconds: not while you wait
            return ask(self.backup)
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


def strange(text: str, language: str | None) -> bool:
    """Chinese or Japanese signs in another language: the model did not understand a very short sentence."""
    return language not in {None, "zh", "ja", "ko", "yue"} and any(ord(c) >= 0x3000 for c in text)


def main(model_name: str) -> None:
    out = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)  # library chatter must not reach the protocol
    import ctranslate2
    import numpy as np
    from faster_whisper import WhisperModel

    card, error = ctranslate2.get_cuda_device_count() > 0, ""
    threads = min(8, max(4, (os.cpu_count() or 8) // 2))

    def load(backup: bool):
        nonlocal error
        name, device, compute = (BACKUP, "cpu", "int8") if backup else (model_name, "cuda", "int8") if card else (model_name, "cpu", "int8")
        if backup and not card:
            return None  # there is nothing better to wait for
        for attempt in (name, model_name) if backup else (name,):  # the small one may not be on this disk
            try:
                model = WhisperModel(attempt, device=device, compute_type=compute, local_files_only=True, cpu_threads=threads)
                list(model.transcribe(np.zeros(16000, dtype=np.float32), language="en")[0])  # loads the GPU kernels
                return model
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
        return None

    ears = Ears(load)
    model = ears.main or ears.backup
    if model is None:
        out.write(json.dumps({"error": error[:300]}) + "\n")
        return
    out.write(json.dumps({"ready": model.model.device}) + "\n")
    # A short noisy sentence is easily taken for another language: use the one of this desktop.
    language = os.environ.get("SKYCLAUDE_WHISPER_LANGUAGE") or (os.environ.get("LANG") or "")[:2].lower()
    language = None if language == "auto" or language not in model.supported_languages else language
    stdin = sys.stdin.buffer
    while header := stdin.readline():
        pcm = stdin.read(json.loads(header)["bytes"])
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0

        def words(model, seconds: int) -> str:
            try:
                window(seconds)
            except (ImportError, AttributeError):
                pass  # another version of faster-whisper: the normal speed
            beam = 2 if model.model.device == "cpu" else 3
            segments, _ = model.transcribe(audio, language=language, beam_size=beam, vad_filter=True, condition_on_previous_text=False,
                                           initial_prompt=os.environ.get("SKYCLAUDE_WHISPER_PROMPT") or None,
                                           # One try, and no more words than fit into the time: unsure of "mute it", it says it 20 times.
                                           **({"temperature": 0.0, "max_new_tokens": 12 + len(audio) * 8 // 16000} if seconds < 30 else {}))
            return " ".join(s.text.strip() for s in segments).strip()

        def ask(model) -> str:
            slow = model.model.device == "cpu"
            seconds = fitting(len(audio), slow)
            text = words(model, seconds)
            if seconds < 30 and (repeats(text) or strange(text, language)):  # with more silence after it, it is sure
                text = words(model, SHORT_S if slow and seconds < SHORT_S else 30)
            return text

        try:
            reply = {"text": ears.text(ask)}
        except Exception as exc:
            reply = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        out.write(json.dumps(reply) + "\n")


if __name__ == "__main__":
    main(sys.argv[1])
