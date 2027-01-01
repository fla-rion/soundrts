# sound.py - Klango bridge stub for upstream SoundRTS's lib/sound.py.
#
# Upstream's real lib/sound.py owns pygame.mixer (init/volume/channels) -
# deliberately not vendored here, see clientmedia.py's module docstring for
# why touching pygame.mixer from inside a guest program is avoided.
#
# distance()/angle()/stereo() below are pure math (no pygame at all) and are
# copied verbatim from upstream - kept for fidelity/possible future use by
# vendored callers. They are no longer dead weight as of 2027-01-01: real
# positional audio (see _KlangoPositionalSoundManager.play below) now goes
# through Klango's own k.audio.pool (a lucia SoundPool), which does its own
# internal stereo math from (listener_x, listener_y, source_x, source_y) -
# so stereo()/angle()/distance() themselves still aren't called by psounds,
# but are kept for fidelity/debugging since they match upstream exactly.
#
# 2027-01-01, second pass (real positional audio): upstream's positional
# audio is a SoundManager that tracks per-source pygame.mixer.Channel
# objects and continuously updates their stereo balance every frame
# (SoundSource._update_volume, confirmed against the real upstream
# lib/sound.py - github.com/fla-rion/soundrts). Rebuilding THAT exact
# Channel-preemption machinery on Klango was still judged not worth it -
# but Klango's k.audio.pool (a 2D sound pool: play_2d(path, listener_x,
# listener_y, source_x, source_y, looping), update_listener_2d(x, y),
# max_distance=) does real distance-based stereo panning internally, which
# covers the actually-audible difference (where is this coming from? how
# close?) without reimplementing SoundSource/channel preemption by hand.
# Used for `play()` (discrete one-shot gameplay events: launch_event's
# attacks/hits/construction/deaths/alerts - see clientgameentity.py) where
# it adds real spatial value and is naturally self-limiting (one-shots).
#
# `play_loop()` (continuous ambient "noise while mining/chopping/damaged",
# see clientgameentity.py's update_noise()) deliberately stays on the OLD
# non-positional, volume-ducked path instead of also going through the
# pool: that path's throttled low AMBIENT_VOLUME is what fixed the
# previously-reported "ambient noise competing with and masking spoken
# answers" symptom (see below), and k.audio.pool's play_2d has no volume
# parameter in its signature (only distance-based attenuation) - routing
# loop-noise through it would most likely undo that fix for exactly the
# sound class that caused it. `play_stereo()` (minimap/tick/order-invalid
# beeps) stays non-positional on purpose too: upstream's OWN real
# play_stereo() is non-positional as well (plays straight to a channel,
# no SoundSource/stereo() call) - so this already matches upstream, not a
# simplification.
#
# What's still lost vs. upstream even with the pool: true per-frame
# repositioning of an already-playing looping sound as its source moves
# (k.audio.pool's play_2d is fire-and-forget per call, no returned handle
# to reposition or stop later - see the "Unklar/nicht verifiziert" note
# this finding closed in the klango-programs skill's REFERENCE.md), the
# "3D" field-of-view culling in immersion mode, and per-sound volume
# control for positional sounds (distance is the only attenuation knob
# the pool exposes). What's kept/gained: every discrete gameplay event
# still fires an audio cue and/or voice announcement, and one-shot events
# (attacks, construction, deaths, alerts) are now genuinely positioned in
# stereo space with distance falloff instead of being centered/flat.

import math
import time

from .. import parameters
from .nofloat import PRECISION

DEFAULT_VOLUME = math.sin(
    math.pi / 4.0
)  # (about .7) volume for each speaker for an "in front of you" message - kept
   # only because Message(...) accepts lv=/rv= defaults using it; Klango's
   # own app.seq_play has no per-channel stereo volume concept, so these
   # values are accepted (see clientmedia._KlangoVoice) and otherwise unused.

main_volume = 0.5
voice_volume = 1.0

# Falloff radius for positional one-shots, in the same fixed-point world
# units as unit.x/unit.y (scaled by PRECISION=1000 - see worldunit.py/
# definitions.py: a unit's declared "sight_range" of a few squares ends up
# in the same thousands-scale once multiplied by PRECISION). ~30 squares
# worth by default: far enough that nearby fighting is clearly audible,
# short enough that the far side of a large map fades out. Overridable via
# parameters.toml/.ini ([default] positional_sound_max_distance = ...)
# without a code change, same convention as other tunables in this port.
DEFAULT_MAX_DISTANCE = 30 * PRECISION


def distance(x1, y1, x2, y2):
    dx = x2 - x1
    dy = y2 - y1
    return math.sqrt(dx * dx + dy * dy)


def angle(x1, y1, x2, y2, o=0):
    """angle of x2,y2 related to player x1,y1,o"""
    d = distance(x1, y1, x2, y2)
    if d == 0:
        return 0
    ac = math.acos((x2 - x1) / d)
    if y2 - y1 > 0:
        a = ac
    else:
        a = -ac
    return a - math.radians(o)


def stereo(x, y, xo, yo, o, volume=1, no_distance=False):
    """Kept for fidelity (see module docstring) - NOT called by `psounds`
    below; k.audio.pool does its own internal stereo math instead."""
    a = angle(x, y, xo, yo, o)
    if no_distance:
        d = 1
    else:
        d = distance(x, y, xo, yo)
        if d < 1:
            d = 1
    vg = (math.sin(a) + 1) / 2.0
    vd = 1 - vg
    vg = math.sin(vg * math.pi / 2.0)
    vd = math.sin(vd * math.pi / 2.0)
    if math.cos(a) < 0:
        k = 1.3
        vg /= k
        vd /= k
    vg = min(vg * volume / d, 1)
    vd = min(vd * volume / d, 1)
    return vg, vd


class _KlangoPositionalSoundManager:
    """Simplified, best-effort stand-in for upstream's SoundManager
    (lib.sound.SoundManager, the real `psounds`). See module docstring for
    exactly what's faithfully real (one-shot positional audio, via
    k.audio.pool) vs. still simplified (ambient loops, stereo() itself).

    Keeps the same method surface used by clientgameentity.py and
    klango_game.py: play, play_loop (non-positional, throttled), play_stereo
    (non-positional, matches upstream), update (re-syncs the pool's listener
    position every frame), stop. `listener` is set to the GameInterface
    instance by klango_game.py, same as upstream, and IS now actually read
    (for its .x/.y) by `play`/`update` below.
    """

    AMBIENT_VOLUME = 0.35
    LOOP_MIN_INTERVAL = 1.2  # seconds between repeats of the same loop key

    listener = None

    def __init__(self):
        self._last_play_time = {}  # sound key -> time.time() of last play
        self._pool = None  # lazily created k.audio.pool(); False = creation failed, don't retry
        self._max_distance = parameters.d.get(
            "positional_sound_max_distance", DEFAULT_MAX_DISTANCE
        )

    def _should_play(self, key, limit):
        if not key:
            return False
        last = self._last_play_time.get(key, 0)
        if time.time() - last < limit:
            return False
        self._last_play_time[key] = time.time()
        return True

    def _play_key(self, key, limit=0, volume=AMBIENT_VOLUME):
        """Old non-positional path: still used by play_loop/play_stereo,
        see module docstring for why those stay on it."""
        if key is None:
            return None
        if not self._should_play(key, limit):
            return None
        from . import sound_cache
        from .. import klango_bridge as kb

        path = sound_cache.sounds.get_sound_path(key)
        if path is not None:
            return kb._play_clip(path, volume=volume)
        return None

    def _get_pool(self):
        if self._pool is False:
            return None
        if self._pool is None:
            from .. import klango_bridge as kb
            from .log import warning

            if kb.K is None:
                return None
            try:
                self._pool = kb.K.audio.pool(max_distance=self._max_distance)
            except Exception as e:
                warning(
                    "soundrts: k.audio.pool() unavailable, positional audio "
                    "falls back to non-positional: %r", e,
                )
                self._pool = False
                return None
        return self._pool

    def _listener_xy(self):
        l = self.listener
        if l is None:
            return 0, 0
        return getattr(l, "x", 0) or 0, getattr(l, "y", 0) or 0

    def play(self, sound, v=1, x=0, y=0, priority=0, limit=0, ambient=False):
        """Upstream signature: play(sound, v, x, y, priority, limit=0,
        ambient=False) where `sound` is already a resolved pygame.mixer
        Sound (via sounds.get_sound(key)). Here `sound` is instead expected
        to be the raw KEY (str) - see clientgameentity.py's patched
        launch_event(), which passes the key straight through instead of
        calling sounds.get_sound() first.

        Real positional audio (2027-01-01): tries Klango's k.audio.pool
        first - genuine stereo panning and distance falloff from the
        listener's (x, y) to this event's (x, y), no extra volume scaling
        (the pool has none, distance is the only attenuation it offers).
        Falls back to the old centered, AMBIENT_VOLUME-scaled one-shot if
        the pool isn't available for any reason."""
        if not self._should_play(sound, limit):
            return None
        from . import sound_cache

        path = sound_cache.sounds.get_sound_path(sound)
        if path is None:
            return None

        pool = self._get_pool()
        if pool is not None:
            lx, ly = self._listener_xy()
            try:
                pool.play_2d(path, lx, ly, x, y, False)
                return None
            except Exception as e:
                from .log import warning

                warning("soundrts: pool.play_2d(%s) failed: %r", path, e)
                self._pool = False  # stop trying for the rest of this game

        from .. import klango_bridge as kb

        kb._play_clip(path, volume=self.AMBIENT_VOLUME * max(0.0, min(1.0, v)))
        return None

    def play_loop(self, sound, v=1, x=0, y=0, priority=0):
        # No real looping ambience in this port (see module docstring) -
        # play it once, throttled, so a "loop" doesn't retrigger every
        # tick, best-effort. Deliberately NOT routed through k.audio.pool
        # (no volume control there) - see module docstring.
        self._play_key(sound, limit=self.LOOP_MIN_INTERVAL, volume=self.AMBIENT_VOLUME * max(0.0, min(1.0, v)))
        return None

    def play_stereo(self, sound, vol=1, limit=0):
        # Matches upstream's own real play_stereo(): non-positional, plays
        # straight through (there listener is a mixer channel; here it's
        # klango_bridge._play_clip). Not a simplification - see module
        # docstring.
        self._play_key(sound, limit, volume=self.AMBIENT_VOLUME * max(0.0, min(1.0, vol)))

    def update(self):
        pool = self._get_pool()
        if pool is None:
            return
        lx, ly = self._listener_xy()
        try:
            pool.update_listener_2d(lx, ly)
        except Exception:
            pass

    def stop(self):
        pass


psounds = _KlangoPositionalSoundManager()


def stop(stop_voice_too=True):
    from .. import klango_bridge as kb

    if stop_voice_too:
        try:
            kb.APP.seq_stop_all()
        except Exception:
            pass
        kb._stop_last_clip()
