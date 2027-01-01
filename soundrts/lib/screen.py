# screen.py - Klango bridge stub for upstream SoundRTS's lib/screen.py.
#
# Upstream draws a subtitle onto SoundRTS's own pygame window. Klango has
# its own window and doesn't show one for this program (see clientmedia.py
# for why touching pygame.display/pygame.mixer from inside a guest program
# is avoided); the text itself still reaches the player through
# klango_bridge.say()/app.seq_play, so the on-screen subtitle has no
# Klango equivalent to render into. This stub only exists so that
# lib/message.py's unconditional "from soundrts.lib.screen import
# screen_subtitle_set" succeeds - it is a no-op.


def screen_subtitle_set(txt):
    pass
