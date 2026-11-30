"""Kokoro voices (hexgrad Kokoro-82M, Apache-2.0) as packaged by sherpa-onnx (kokoro-int8-multi-lang-v1_0): one model and one voices.bin
holding 54 voices. A voice is picked with --sid (its position in the list below, which is the order of the speaker names stored in the
model) and the language with --kokoro-lang (from the voice id's first letter, as in Kokoro's own naming)."""
from __future__ import annotations

PACK = "kokoro-int8-multi-lang-v1_0"          # folder name inside the archive
DEFAULT_VOICE = "af_heart"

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
RECOMMENDED = ("af_heart", "af_bella", "am_michael", "am_fenrir", "bf_emma", "bm_george", "ff_siwis", "hf_alpha", "if_sara", "jf_alpha", "pf_dora", "zf_xiaoxiao")


def voices() -> list[dict]:
    out = []
    for sid, vid in enumerate(VOICE_IDS):
        lang, _ = LANGS[vid[0]]
        out.append({"id": vid, "sid": sid, "name": vid.split("_", 1)[1].replace("_", " ").title(), "language": lang,
                    "gender": "female" if vid[1] == "f" else "male", "recommended": vid in RECOMMENDED})
    return out


def sid(voice: str) -> int:
    return VOICE_IDS.index(voice) if voice in VOICE_IDS else VOICE_IDS.index(DEFAULT_VOICE)


def lang(voice: str) -> str:
    v = voice if voice in VOICE_IDS else DEFAULT_VOICE
    return LANGS[v[0]][1]
