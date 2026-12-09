"""Local STT language auto-detect A/B on real housemate utterances (en/vi bilingual).

Reproduces the 2026-12-09 decision to move ``stt.local`` to ``large-v3`` + GPU with
``language: ''`` (auto). Run with the gateway's dependency env, e.g.::

    ~/.hermes/installs/<install>/environments/<gen>/venv/bin/python bench/stt_lang.py

Results (real clips from ``~/.hermes/cache/audio``, forced-language ground truth;
production kwargs mirrored: beam 5, vad 500 ms, no_speech 0.6, logprob -1.0):

    clip (truth)        small/cpu/int8        large-v3/cpu/int8   large-v3/cuda/fp16
    en 2.9s             id 0.48  WRONG        id 0.43  WRONG      en 0.50   0.76 s
    vi 7.3s             vi  garbled text      —                  vi  clean  0.92 s
    en 1.3s             en 0.54               en 0.25  12.9 s    en 0.29   0.66 s
    vi 4.1s             vi  2.5 s             vi 0.99  13.7 s    vi 0.99   0.82 s
    silence 0.8s        en 0.35 (empty)       —                  nn  (correct) 0.3 s
    en 18.4s corpus     en 1.00  3.4 s        —                  en 1.00   1.43 s

Lessons:
- CPU + model size does NOT save detection (large-v3/cpu still misreads the hard clip)
  and costs ~14 s/utterance. GPU is what fixes both accuracy and latency.
- Do NOT gate on ``language_probability``: short clips score 0.29-0.5 even when the
  detection is correct. If a safety net is ever needed, compare avg logprob across a
  forced-en and a forced-vi pass instead.
- Forcing ``language="en"`` on Vietnamese audio makes large-v3 TRANSLATE it to English.
- ``pho-whisper-large-ct2`` (cached in the HF hub cache) is vi-leaning; wrong tool for
  bilingual routing. Untried knob: ``stt.local.initial_prompt`` (vocab bias).
- Keep only ONE WhisperModel resident per GPU or the second load OOMs (12 GB card).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from faster_whisper import WhisperModel

HOME = Path.home()
CLIPS = [
    ("en 2.9s", HOME / ".hermes/cache/audio/audio_a022eb2dfe91.wav"),
    ("vi 7.3s", HOME / ".hermes/cache/audio/audio_f7d849810f4a.wav"),
    ("en 1.3s", HOME / ".hermes/cache/audio/audio_720e21ec5556.wav"),
    ("vi 4.1s", HOME / ".hermes/cache/audio/audio_c0af5648f65d.wav"),
    ("silence 0.8s", HOME / ".hermes/cache/audio/audio_1e4249a82898.wav"),
    ("en 18.4s", HOME / "workspace/sample_audio_files_for_speech_recognition.wav"),
]

# Mirrors tools.transcription_local.build_local_transcribe_kwargs (Hermes core).
KWARGS = dict(
    beam_size=5,
    condition_on_previous_text=False,
    vad_filter=True,
    vad_parameters=dict(min_silence_duration_ms=500),
    no_speech_threshold=0.6,
    log_prob_threshold=-1.0,
)


def run(model: object, path: Path, language: str | None) -> dict:
    t0 = time.monotonic()
    segments, info = model.transcribe(str(path), language=language, **KWARGS)  # type: ignore[attr-defined]
    return {
        "text": " ".join(s.text.strip() for s in segments).strip(),
        "detected": getattr(info, "language", None),
        "prob": round(float(getattr(info, "language_probability", 0.0)), 3),
        "seconds": round(time.monotonic() - t0, 2),
    }


def main(force: str | None = None) -> None:
    """``--force en|vi`` for the ground-truth pass, else AUTO on each config."""
    import gc
    import sys

    force = sys.argv[sys.argv.index("--force") + 1] if "--force" in sys.argv else None
    configs = [("large-v3", "cuda", "float16"), ("small", "cpu", "int8")]
    if force:
        configs = configs[:1]
    for name, device, compute in configs:
        m = WhisperModel(name, device=device, compute_type=compute)
        run(m, CLIPS[0][1], force or "en")  # warm-up (load + compile)
        out = {label: run(m, p, force) for label, p in CLIPS if p.exists()}
        print(f"### AUTO {name}/{device}/{compute} (forced={force})\n"
              f"{json.dumps(out, ensure_ascii=False, indent=1)}", flush=True)
        del m
        gc.collect()
        time.sleep(1)


if __name__ == "__main__":
    main()
