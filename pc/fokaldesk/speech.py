"""Speech recognition on this computer: which languages there are, and their models."""

# name, model, size in MB. All are under the Apache 2.0 licence, except Czech, which is MIT.
LANGS = {
    "en-us": ("English (US)", "vosk-model-small-en-us-0.15", 40),
    "en-in": ("English (India)", "vosk-model-small-en-in-0.4", 36),
    "hi": ("\u0939\u093f\u0928\u094d\u0926\u0940 (Hindi)", "vosk-model-small-hi-0.22", 42),
    "es": ("Espa\u00f1ol", "vosk-model-small-es-0.42", 39),
    "fr": ("Fran\u00e7ais", "vosk-model-small-fr-0.22", 41),
    "de": ("Deutsch", "vosk-model-small-de-0.15", 45),
    "it": ("Italiano", "vosk-model-small-it-0.22", 48),
    "pt": ("Portugu\u00eas", "vosk-model-small-pt-0.3", 31),
    "nl": ("Nederlands", "vosk-model-small-nl-0.22", 39),
    "pl": ("Polski", "vosk-model-small-pl-0.22", 50),
    "cs": ("\u010ce\u0161tina", "vosk-model-small-cs-0.4-rhasspy", 44),
    "tr": ("T\u00fcrk\u00e7e", "vosk-model-small-tr-0.3", 35),
    "ru": ("\u0420\u0443\u0441\u0441\u043a\u0438\u0439", "vosk-model-small-ru-0.22", 45),
    "vn": ("Ti\u1ebfng Vi\u1ec7t", "vosk-model-small-vn-0.4", 32),
    "ca": ("Catal\u00e0", "vosk-model-small-ca-0.4", 42),
}
FILLERS = {"um", "uh", "uhm", "umm", "erm", "er", "hmm", "hm", "mm", "mhm", "huh", "ah", "\u00e4h", "\u00e4hm", "euh", "eh", "\u0905\u0902", "\u0939\u092e\u094d\u092e"}


def choices():
    return [(k, v[0]) for k, v in LANGS.items()]


def recognizer(lang="en-us"):
    """Downloads the model the first time."""
    import vosk
    vosk.SetLogLevel(-1)
    try:
        r = vosk.KaldiRecognizer(vosk.Model(model_name=LANGS.get(lang, LANGS["en-us"])[1]), 16000)
    except SystemExit:      # how vosk reports an unknown model
        raise OSError("the speech model could not be downloaded")
    r.SetWords(True)
    return r
