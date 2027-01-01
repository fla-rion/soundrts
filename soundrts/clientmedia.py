# clientmedia.py - Klango bridge replacement for upstream SoundRTS's
# clientmedia.py.
#
# The upstream module calls lib.sound.init() -> pygame.mixer.pre_init(...) +
# pygame.mixer.set_num_channels(...). pygame.mixer is process-global and
# Klango itself already owns it (Klango is a pygame/SDL2 app) - re-init'ing
# it or changing the global channel count from inside a guest program would
# risk corrupting Klango's own audio. So this replacement never touches
# pygame.mixer at all: voice output goes through Klango's own app.seq_play
# instead of SoundRTS's VoiceChannel/pygame.mixer.Channel(0).
#
# sound_cache.sounds (lib/sound_cache.py) is still used unchanged: it is
# pygame.mixer-safe by itself (pygame.mixer.Sound objects are only
# constructed lazily, on demand, and every message number used by the menu
# layer ported so far resolves to *text* from res/ui/tts.txt before that
# would ever happen - see klango_bridge.resolve_text).

from . import klango_bridge as kb
from .lib.sound_cache import sounds
from .version import VERSION


class _KlangoVoice:
    """Same public method names as upstream lib.voice.voice, so vendored
    modules that do `from .clientmedia import voice` / `voice.alert(...)`
    keep working unchanged. Extra positional/keyword args from upstream
    call sites (lv=, rv=, interruptible=, keep_key=) are accepted and
    ignored - Klango's own seq_play queue replaces that machinery."""

    def alert(self, parts, *a, **kw):
        kb.say(parts, stop_first=True)

    def important(self, parts, *a, **kw):
        kb.say(parts, stop_first=True)

    def confirmation(self, parts, *a, **kw):
        kb.say(parts)

    def menu(self, parts, *a, **kw):
        kb.say(parts)

    def info(self, parts, *a, **kw):
        kb.say(parts)

    def item(self, parts, *a, **kw):
        kb.say(parts)

    def update(self):
        pass

    def silent_flush(self):
        pass

    def flush(self, interruptible=True):
        pass


voice = _KlangoVoice()


def app_title():
    return f"SoundRTS {VERSION} {sounds.__class__.__name__}"


def get_fullscreen():
    return False


def toggle_fullscreen():
    kb.say(["Vollbild wird in Klango nicht gebraucht."])


def modify_volume(incr):
    # Klango has its own volume controls (F5/F6); not reachable yet anyway
    # since the in-game key bindings (lib/bindings.py) are not ported.
    pass


def init_media():
    """Load the text/sound tables (res/ui/tts.txt etc.) so message numbers
    resolve to words. Does NOT touch pygame.mixer - see module docstring."""
    from .lib.resource import res

    sounds.load_default(res)


def close_media():
    pass


def play_sequence(names):
    """Play each part in order (used for mission intros). Upstream uses
    voice.important() per item, which blocks on the real voice channel
    until each line finishes; Klango's seq_play is queued and
    non-blocking, so this simplifies to: enqueue each line in order."""
    for name in names:
        kb.say([name])
