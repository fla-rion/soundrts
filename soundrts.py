# -*- coding: utf-8 -*-
# soundrts.py - Klango 4 program entry point.
#
# Ports SoundRTS (github.com/fla-rion/soundrts, a fork of soundmud/
# soundrts - an audio-only real-time strategy game) to Klango. The actual
# game code lives unchanged (or lightly patched, see comments in those
# files) in the sibling soundrts/ package; clientmedia.py, clientmenu.py
# and klango_game.py there are Klango-native replacements for the parts
# that talked to pygame directly. klango_menus.py adapts the top menu
# logic from upstream clientmain.py (not vendored as-is - see its
# docstring for why).
#
# Scope of this first pass: main menu, training game against the
# computer, hosting/joining a multiplayer server - all reachable, and the
# world simulation + network order exchange really run. NOT yet ported:
# the actual in-game screen (unit selection, build/train/attack orders,
# fog-of-war announcements, positional sound) - see klango_game.py's
# docstring and the session's final report for why and what's next.

# The vendored soundrts/ package mixes relative imports (``from . import
# config``) with absolute ones written for a normally-installed top-level
# "soundrts" package (``from soundrts import parameters``, see paths.py).
# Klango loads this entry file as ``klango_installed_soundrts``, not as a
# real top-level "soundrts" - so those absolute imports raise
# ModuleNotFoundError unless "soundrts" is also resolvable on sys.path.
# Putting this program's own folder on sys.path makes plain "import
# soundrts" resolve the sibling soundrts/ directory directly, and importing
# everything through that same absolute name (instead of mixing in our own
# relative ".soundrts") keeps it to ONE loaded copy of each module - two
# copies would mean two independent "config"/"res" singletons silently
# going out of sync.
import os
import sys

_PROGRAM_DIR = os.path.dirname(os.path.abspath(__file__))
if _PROGRAM_DIR not in sys.path:
    sys.path.insert(0, _PROGRAM_DIR)

from klango4.programs.progutil import show_readme, this_is_the_first_time

from soundrts import config
from soundrts import klango_bridge as kb
from soundrts import paths
from soundrts.clientmedia import close_media, init_media
from soundrts.klango_menus import TrainingMenu, modify_login, multiplayer_menu
from soundrts.lib import log
from soundrts.lib.log import exception
from soundrts.lib.resource import res


def run(app):
    log.init_file_logging(paths.CLIENT_LOG_PATH)
    kb.set_app(app)
    init_media()
    try:
        if this_is_the_first_time("soundrts"):
            show_readme(app)
        _main_menu(app)
    finally:
        close_media()
        kb.set_app(None)


def _campaign_menu(app):
    """Story-/Kampagnenmodus: Missionsfolge mit Fortschritt (campaign.py,
    vendored unchanged) statt eines einzelnen Trainingsspiels. Entdeckt
    automatisch alles unter single/<name>/ (siehe lib/resource.py:
    _campaigns()) - aktuell "campaign" (Hauptkampagne, 13 Missionen) und
    "orc" (einzelne Zusatzmission)."""
    campaigns = res.campaigns()
    if not campaigns:
        app._dialogSplash("*Keine Kampagne gefunden.")
        return
    labels = [kb.resolve_text(c.title) or c.name for c in campaigns]
    choice = app._dialogSelectTextFromList("Kampagne waehlen", labels)
    if isinstance(choice, (tuple, list)) and choice:
        choice = choice[0]
    if not isinstance(choice, int) or not (1 <= choice <= len(campaigns)):
        return
    campaigns[choice - 1].run()


def _main_menu(app):
    while True:
        items = [
            "Trainingsspiel gegen den Computer",
            "Kampagne spielen (Story-Modus)",
            "Mehrspieler: Server verbinden oder hosten",
            "Login aendern (aktuell: " + config.login + ")",
            "Ueber SoundRTS / Lizenz",
            "Beenden",
        ]
        choice = app._dialogSelectTextFromList("SoundRTS", items)
        if isinstance(choice, (tuple, list)) and choice:
            choice = choice[0]
        if choice is None or choice == 6:
            return
        try:
            if choice == 1:
                TrainingMenu().run()
            elif choice == 2:
                _campaign_menu(app)
            elif choice == 3:
                multiplayer_menu()
            elif choice == 4:
                modify_login()
            elif choice == 5:
                show_readme(app)
        except SystemExit:
            raise
        except Exception:
            exception("error in the SoundRTS Klango menu")
            app._dialogSplash("*Fehler in SoundRTS, siehe Protokoll.")
