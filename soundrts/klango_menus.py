# klango_menus.py - menu-building logic adapted from upstream SoundRTS's
# clientmain.py. Not a straight vendor: clientmain.py's top-level code
# (locale.setlocale, logging handler setup incl. an HTTP log handler,
# PYGAME_HIDE_SUPPORT_PROMPT, pygame import) runs unconditionally at
# import time and would reconfigure process-global state (Python's own
# logging handlers in particular) that Klango itself may rely on - so it
# was not vendored. The menu-building *functions* below are copied with
# only import-path changes, adapted to run standalone.

from . import config
from . import msgparts as mp
from . import discovery
from . import klango_bridge as kb
from .clientmedia import voice
from .clientmenu import CLOSE_MENU, Menu, input_string
from .clientserver import connect_and_play, server_delay, start_server_and_connect
from .definitions import rules, style
from .game import TrainingGame
from .lib.log import warning
from .lib.msgs import nb2msg
from .lib.resource import res
from .metaserver import servers_list
from .version import server_is_compatible


def choose_server_ip_in_a_list():
    servers = servers_list(voice)
    try:
        local = discovery.local_server()
        if local:
            version, port, login = local[1].split(" ", 2)
            servers.insert(
                0, " ".join(("0", local[0], version, local[0] + "_" + login, port))
            )
    except Exception:
        warning("error while searching for a local server")
    total = 0
    compatible = 0
    menu = Menu()
    for s in servers:
        if s == "":
            continue
        try:
            _, ip, version, login, port = s.split()
        except ValueError:
            warning("line not recognized from the metaserver: %s", s)
        else:
            total += 1
            if server_is_compatible(version):
                compatible += 1
                delay = server_delay(ip, port)
                if delay is not None:
                    menu.append(
                        [login],
                        (connect_and_play, ip, port),
                        [f"{int(delay * 1000)}ms", ","] + mp.SERVER_HOSTED_BY + [login],
                    )
    if menu.choices:
        menu.choices.sort(key=lambda x: int(x[2][0][:-2]))
    menu.title = nb2msg(compatible) + mp.SERVERS_ON + nb2msg(total)
    menu.append(mp.CANCEL2, None, mp.GO_BACK_TO_PREVIOUS_MENU)
    menu.run()


def enter_server_ip():
    host = input_string([], r"^[A-Za-z0-9\.]$")
    if host == "":
        host = "localhost"
    if host:
        connect_and_play(host)


def host_a_server():
    # Klango bridge patch: de-prioritized, not removed (see final report) -
    # hosting registers this machine as a public server with the upstream
    # SoundMud metaserver (jlpo.free.fr, see servermain.py/metaserver.py),
    # third-party infrastructure that shouldn't be used accidentally from a
    # menu item that reads like "host/join, pick one". A confirmation with
    # "no" first (app._dialogChoiceNoYes) makes that explicit before
    # anything actually starts.
    app = kb.APP
    if app is None:
        return
    confirmed = app._dialogChoiceNoYes(
        "Eigenen SoundRTS-Server hosten? Das ist fuer erfahrene Nutzer - "
        "der Server meldet sich beim oeffentlichen SoundRTS-Metaserver an "
        "(jlpo.free.fr), einer fremden Infrastruktur, die nicht zu Klango "
        "gehoert."
    )
    if confirmed:
        start_server_and_connect([])


def multiplayer_menu():
    if config.login == "player":
        voice.alert(mp.ENTER_NEW_LOGIN)
        modify_login()
    menu = Menu(
        mp.MAKE_A_SELECTION,
        [
            (mp.CHOOSE_SERVER_IN_LIST, choose_server_ip_in_a_list),
            (mp.ENTER_SERVER_IP, enter_server_ip),
            (
                ["Erweitert: eigenen Server hosten (registriert sich beim "
                 "oeffentlichen SoundRTS-Metaserver)"],
                host_a_server,
            ),
            (mp.CANCEL, None),
        ],
    )
    menu.run()


def modify_login():
    login = input_string(
        mp.ENTER_NEW_LOGIN + mp.USE_LETTERS_AND_NUMBERS_ONLY, "^[a-zA-Z0-9]$"
    )
    if login is None:
        voice.alert(mp.CURRENT_LOGIN_KEPT)
    elif (len(login) < 1) or (len(login) > 20):
        voice.alert(mp.BAD_LOGIN + mp.CURRENT_LOGIN_KEPT)
    else:
        voice.alert(mp.NEW_LOGIN + [login])
        config.login = login
        config.save()


class TrainingMenu:
    """Adapted unchanged from clientmain.py's TrainingMenu - pure Menu/
    game-logic, no pygame involved in the original either."""

    def _add_ai(self, ai_type):
        self._players.append(ai_type)
        self._factions.append("random_faction")
        self._players_menu.update_menu(self._build_players_menu())

    def _run_game(self):
        alliances = ["1"] + ["2"] * (len(self._players) - 1)
        TrainingGame(self._map, self._players, self._factions, alliances).run()
        return CLOSE_MENU

    def _set_faction(self, pn, r):
        self._factions[pn] = r
        self._players_menu.update_menu(self._build_players_menu())

    def _add_faction_menus(self, menu):
        for pn, (p, pr) in enumerate(zip(self._players, self._factions)):
            for r in ["random_faction"] + rules.factions:
                if r != pr:
                    menu.append([p] + style.get(r, "title"), (self._set_faction, pn, r))

    def _build_players_menu(self):
        menu = Menu()
        if len(self._players) < self._map.nb_players_max:
            self._add_ai_invite_menu(menu)
        if len(self._players) >= self._map.nb_players_min:
            menu.append(mp.START, self._run_game)
        if len(rules.factions) > 1:
            self._add_faction_menus(menu)
        menu.append(mp.CANCEL, CLOSE_MENU, mp.CANCEL_THIS_GAME)
        return menu

    def _add_ai_invite_menu(self, menu):
        menu.append(mp.INVITE + mp.QUIET_COMPUTER, (self._add_ai, "easy"))
        menu.append(mp.INVITE + mp.AGGRESSIVE_COMPUTER, (self._add_ai, "aggressive"))
        menu.append(
            mp.INVITE + mp.AGGRESSIVE_COMPUTER + nb2msg(2), (self._add_ai, "ai2")
        )

    def _open_players_menu(self, m):
        self._players = [config.login]
        self._factions = ["random_faction"]
        self._map = m
        res.set_map(m)
        try:
            self._players_menu = self._build_players_menu()
            self._players_menu.loop()
        finally:
            res.set_map()

    def run(self):
        menu = Menu(mp.START_A_GAME_ON, remember="mapmenu")
        for m in res.multiplayer_maps():
            menu.append(m.title, (self._open_players_menu, m))
        menu.append(mp.QUIT2, None)
        menu.run()
