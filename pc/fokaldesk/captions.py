"""Live captions, transcribed on this computer with Vosk."""
import json, queue, threading, time

import numpy as np


class Captions:
    def __init__(self, on_text, on_words=lambda w: None):
        self.on_words = on_words
        self.on_text, self.q, self.status, self.on = on_text, queue.Queue(200), "off", False
        self.run_no = 0

    def start(self, lang="en-us"):
        """Also changes the language while running."""
        self.run_no += 1
        self.on, self.status = True, "loading"
        threading.Thread(target=self._run, args=(self.run_no, lang), daemon=True, name="captions").start()

    def stop(self):
        self.run_no += 1
        self.on, self.status = False, "off"

    def feed(self, x):
        if self.on:
            try:
                self.q.put_nowait(x)
            except queue.Full:
                pass

    def _run(self, no, lang):
        try:
            from .speech import recognizer
            rec = recognizer(lang)      # downloads about 40 MB once
        except BaseException as e:
            if no == self.run_no:
                self.status, self.on = "unavailable: %s" % (e or "could not load the speech model"), False
            return
        if no != self.run_no:
            return
        self.status, began = "on", None
        rest = np.zeros(0, np.float32)
        while no == self.run_no:
            try:
                x = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            x = np.concatenate([rest, x])
            n = len(x) // 3 * 3
            rest = x[n:]
            b = (x[:n].reshape(-1, 3).mean(1) * 32767).astype(np.int16).tobytes()
            began = began or time.monotonic() - len(x) / 48000
            if rec.AcceptWaveform(b):
                r = json.loads(rec.Result())
                t = r["text"]
                self.on_words([(w["word"], began + w["start"], began + w["end"]) for w in r.get("result", ())])
            else:
                t = json.loads(rec.PartialResult())["partial"]
            if t:
                self.on_text(t)
