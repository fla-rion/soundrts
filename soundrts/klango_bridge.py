# klango_bridge.py - shared state between the SoundRTS code (vendored mostly
# unchanged) and the Klango program shell (soundrts.py, clientmedia.py,
# clientmenu.py, klango_game.py). Not part of upstream SoundRTS.
#
# Sound resolution: mirrors SoundCache.translate_sound_number()'s lookup
# order (text table -> NB_ENCODE_SHIFT numeric decode -> real sound file),
# but instead of building a pygame.mixer.Sound for the "real sound" case
# (upstream, and what translate_sound_number() itself still does), it
# resolves to a filesystem path and plays it through Klango's OWN audio
# API (k.audio.sound) - never through pygame.mixer directly. See
# lib/sound_cache.py's get_sound_path() for the path-lookup half of this.
#
# 2027-01-01: confirmed working via live testing (k.audio.sound(path) does
# NOT auto-play on construction - is_playing is False right after
# construction, True right after calling .play() - so the explicit .play()
# call below is required, not just a defensive no-op). The earlier
# "gid_ui" hypothesis for "plays but nothing is heard" was never actually
# exercised (app.gid_ui isn't a real attribute on this Klango build) and
# turned out not to be the issue - removed. The real complaint turned out
# to be volume/overlap: gameplay sound effects (fired via lib/sound.py's
# psounds, non-positional in this port) play at full volume concurrently
# with speech instead of sitting quietly in the background the way
# upstream's real positional audio would - see volume= parameter below and
# lib/sound.py's reduced-volume calls into it.

from .lib.log import warning
import re

APP = None  # the current Klango `app` object, set once from run(app)
K = None  # klango4.programs.api.scope(app), for k.audio etc.

_last_clip = None  # most recently started k.audio.sound() instance


def set_app(app):
    global APP, K
    APP = app
    if app is None:
        K = None
    else:
        from klango4.programs import api

        K = api.scope(app)


def _iter_parts(list_of_sound_numbers):
    """Yield ("text", str) or ("sound", path) for each part, in order.
    Mirrors lib.sound_cache.SoundCache.translate_sound_number()'s lookup
    order exactly (see that method's docstring) - just split into two
    outcomes instead of returning a pygame.mixer.Sound for the sound case."""
    from .lib.msgs import NB_ENCODE_SHIFT
    from .lib.sound_cache import sounds

    for sn in list_of_sound_numbers:
        key = "%s" % sn
        txt = sounds.text(key)
        if txt is not None:
            yield ("text", txt)
            continue
        if re.match("^[0-9]+$", key) is not None and int(key) >= NB_ENCODE_SHIFT:
            yield ("text", "%s" % (int(key) - NB_ENCODE_SHIFT))
            continue
        path = sounds.get_sound_path(key)
        if path is not None:
            yield ("sound", path)
            continue
        # same fallback as translate_sound_number(): treat the raw key as text
        yield ("text", key)


def resolve_text(list_of_sound_numbers):
    """Turn a SoundRTS message-part list into one spoken string, text parts
    only (sound-clip parts are dropped). Used where only a plain string is
    wanted (e.g. a dialog title), not for actually announcing a message -
    use say() for that."""
    if not list_of_sound_numbers:
        return ""
    texts = [t for kind, t in _iter_parts(list_of_sound_numbers) if kind == "text"]
    return " ".join(t for t in texts if t).strip()


def _play_clip(path, volume=1.0):
    """Play one .ogg via Klango's own audio engine. `volume` is 0..1 -
    callers that aren't foreground speech/confirmation (i.e. lib/sound.py's
    psounds, ambient/gameplay one-shots) should pass something quieter than
    the 1.0 default so they don't compete with speech for attention."""
    global _last_clip
    if K is None:
        return None
    try:
        inst = K.audio.sound(path)
    except Exception as e:
        warning("soundrts: k.audio.sound(%s) raised: %r", path, e)
        return None
    if inst is None:
        return None
    set_volume = getattr(inst, "set_volume", None)
    if callable(set_volume):
        try:
            set_volume(volume)
        except Exception:
            pass
    play_fn = getattr(inst, "play", None)
    if callable(play_fn):
        try:
            play_fn()
        except Exception as e:
            warning("soundrts: %s.play() raised: %r", path, e)
    _last_clip = inst
    return inst


def _stop_last_clip():
    global _last_clip
    if _last_clip is not None:
        try:
            _last_clip.stop()
        except Exception:
            pass
        _last_clip = None


def say(list_of_sound_numbers, stop_first=False):
    app = APP
    if app is None:
        return
    if not list_of_sound_numbers:
        return
    if stop_first:
        try:
            app.seq_stop_all()
        except Exception:
            pass
        _stop_last_clip()

    texts = []
    clip_paths = []
    for kind, value in _iter_parts(list_of_sound_numbers):
        if kind == "text":
            if value:
                texts.append(value)
        else:
            clip_paths.append(value)

    # Best-effort only: clips and speech are not strictly sequenced against
    # each other (see module docstring / final report) - clips fire first,
    # then any text is spoken through Klango's own seq_play queue.
    for path in clip_paths:
        _play_clip(path)

    text = " ".join(texts).strip()
    if text:
        app.seq_play("*" + text)
