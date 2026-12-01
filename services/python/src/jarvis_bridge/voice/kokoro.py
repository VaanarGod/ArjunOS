"""Kokoro voices (hexgrad Kokoro-82M, Apache-2.0) as packaged by sherpa-onnx (kokoro-int8-multi-lang-v1_0): one model and one voices.bin
holding 54 voices. A voice is picked with --sid (its position in the list below, which is the order of the speaker names stored in the
model) and the language with --kokoro-lang (from the voice id's first letter, as in Kokoro's own naming)."""
from __future__ import annotations
import json
from pathlib import Path

PACK = "kokoro-int8-multi-lang-v1_0"          # folder name inside the archive
DEFAULT_VOICE = "xm_jarvis"                   # the blended British voice below

# Kokoro's voice ids: <language letter><f|m>_<name>. Order = speaker id.
VOICE_IDS = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova", "af_river", "af_sarah", "af_sky",
    "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx", "am_puck", "am_santa",
    "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
    "ef_dora", "em_alex", "ff_siwis", "hf_alpha", "hf_beta", "hm_omega", "hm_psi", "if_sara", "im_nicola",
    "jf_alpha", "jf_gongitsune", "jf_nezumi", "jf_tebukuro", "jm_kumo", "pf_dora", "pm_alex", "pm_santa",
    "zf_xiaobei", "zf_xiaoni", "zf_xiaoxiao", "zf_xiaoyi", "zm_yunjian", "zm_yunxi", "zm_yunxia", "zm_yunyang",
    "em_santa",                               # added later at the end (speaker id 53)
)
# letter -> (language shown to the user, --kokoro-lang value = an espeak-ng voice in the package; "en" is British English there)
LANGS = {"a": ("English (US)", "en-us"), "b": ("English (UK)", "en"), "e": ("Spanish", "es"), "f": ("French", "fr"),
         "h": ("Hindi", "hi"), "i": ("Italian", "it"), "j": ("Japanese", "ja"), "p": ("Portuguese (Brazil)", "pt-br"), "z": ("Chinese", "zh")}
# Kokoro's own quality notes rate these the best of each language; shown first and ticked by default.
RECOMMENDED = ("xm_jarvis", "af_heart", "af_bella", "am_michael", "am_fenrir", "bf_emma", "bm_george", "ff_siwis", "hf_alpha", "if_sara", "jf_alpha", "pf_dora", "zf_xiaoxiao")


# Voices made by mixing Kokoro's own voice styles (a weighted average of their style vectors; no other recordings involved).
# Ids start with "x". sherpa-onnx only accepts a voices.bin with the model's own number of voices, so a blend is written into the
# last slot (SLOT) of a copy of voices.bin, kept next to the package (see blend_file) and made again when the mix changes.
# `length` > 1 speaks a little slower (calmer); the user's speed setting is applied on top.
BLENDS = {
    "xm_jarvis": {"name": "Jarvis", "language": "English (UK)", "lang": "en", "gender": "male", "mix": {"bm_fable": 0.6, "bm_lewis": 0.4}, "length": 1.08,
                  "note": "A calm British voice: Fable and Lewis mixed, slightly slower."},
}
SLOT = len(VOICE_IDS) - 1
STYLE_FLOATS = 510 * 256                      # one voice's style table (510 x 1 x 256 float32)
ALL_IDS = (*BLENDS, *VOICE_IDS)


def voices() -> list[dict]:
    out = [{"id": vid, "sid": SLOT, "name": b["name"], "language": b["language"], "gender": b["gender"], "recommended": True,
            "blend": " + ".join(f"{k.split('_', 1)[1].title()} {round(w * 100)}%" for k, w in b["mix"].items())}
           for vid, b in BLENDS.items()]
    for sid, vid in enumerate(VOICE_IDS):
        lang, _ = LANGS[vid[0]]
        out.append({"id": vid, "sid": sid, "name": vid.split("_", 1)[1].replace("_", " ").title(), "language": lang,
                    "gender": "female" if vid[1] == "f" else "male", "recommended": vid in RECOMMENDED, "blend": None})
    return out


def sid(voice: str) -> int:
    if voice in BLENDS: return SLOT
    return VOICE_IDS.index(voice) if voice in VOICE_IDS else VOICE_IDS.index("af_heart")


def lang(voice: str) -> str:
    if voice in BLENDS: return BLENDS[voice]["lang"]
    v = voice if voice in VOICE_IDS else "af_heart"
    return LANGS[v[0]][1]


def length(voice: str) -> float:
    return BLENDS[voice]["length"] if voice in BLENDS else 1.0


def blend_file(voices_bin: Path, voice: str) -> Path:
    """A copy of voices.bin with `voice`'s mix in slot SLOT, made once (and again when the mix changes) beside the original."""
    import array, hashlib
    b = BLENDS[voice]
    key = hashlib.sha256(json.dumps(b["mix"], sort_keys=True).encode()).hexdigest()[:12]
    out = voices_bin.with_name(f"voices-{voice}-{key}.bin")
    if out.is_file() and out.stat().st_size == voices_bin.stat().st_size: return out
    raw = voices_bin.read_bytes()
    table = array.array("f"); table.frombytes(raw)
    if len(table) != len(VOICE_IDS) * STYLE_FLOATS: raise ValueError("voices.bin is not the expected Kokoro package")
    parts = [(table[VOICE_IDS.index(k) * STYLE_FLOATS:(VOICE_IDS.index(k) + 1) * STYLE_FLOATS], w) for k, w in b["mix"].items()]
    mixed = array.array("f", (sum(w * v[i] for v, w in parts) for i in range(STYLE_FLOATS)))
    table[SLOT * STYLE_FLOATS:(SLOT + 1) * STYLE_FLOATS] = mixed
    tmp = out.with_suffix(".tmp"); tmp.write_bytes(table.tobytes()); tmp.replace(out)
    for old in voices_bin.parent.glob(f"voices-{voice}-*.bin"):        # an older mix of the same voice
        if old != out: old.unlink(missing_ok=True)
    return out
