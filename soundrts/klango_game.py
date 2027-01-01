# klango_game.py - Klango-native replacement for upstream SoundRTS's
# clientgame.py (the real GameInterface). Ported 2027-01-01 "with all
# commands" (user request) - see the final report for the complete list of
# what's in vs. deliberately left out.
#
# game.py imports this module *as* `clientgame` (see game.py's "from .
# import klango_game as clientgame" line), so the class below must stay
# named GameInterface and keep the constructor/contract pieces game.py and
# worldclient.py call directly: server.interface = self, queue_srv_event,
# the _ask_for_update/_time_to_ask_for_next_update tick pump, run_game(),
# and world/player/real_speed properties.
#
# Architecture choice: a Klango "channels=1" screen was considered (see
# PROGRAMS.md) but rejected - upstream itself has exactly ONE focused game
# mode (no picture-in-picture, no secondary view), so run_game() instead
# calls app.loop(self._step) directly, the same foreground-takeover
# pattern Klango's own Adventurium program uses for its text-adventure
# screen. This blocks the caller (klango_menus.TrainingMenu/
# multiplayer_menu) exactly like upstream's blocking _loop() did.
#
# What's ported (the real command surface, from res/ui/bindings.txt - see
# klango_keys.py for the key-name translation and every known-uncertain
# mapping): examine, move the cursor across the map (select_square and the
# scouted/conflict/unknown/resource square jumps), select a target,
# give/queue/repeat orders (select_order, order_shortcut, validate,
# default, do_again), select/group/recall units (select_unit, select_units,
# command_unit, group, ungroup, set_group, append_group, recall_group),
# zoom, immersion mode + rotate, escape, help, objectives, the in-game menu
# (gamemenu: quit/speed/save/continue), say/say_players (chat), resource/
# food/unit status, the talking clock, cheat toggle/change_player (when
# the server allows cheats), console/cmd (when the server allows cheats),
# reload_parameters, voice history navigation.
#
# What's deliberately NOT ported (display- or pygame-input-only, or dev
# tools with no bindings.txt entry - see also lib/sound.py's and
# clientgameentity.py's docstrings for the sound-side simplifications):
#   - display()/display_metrics()/_display_target_info() and all of
#     clientgamegridview.GridView (pure pygame screen drawing) - never
#     called, grid_view is not even instantiated.
#   - mouse selection (_process_fullscreen_mode_mouse_event) - Klango has
#     no mouse-driven grid; BACKSLASH (command_unit) is the keyboard
#     equivalent upstream itself provides for "click the object under the
#     cursor", kept.
#   - fullscreen toggle, toggle_tick (display-metrics toggle) - no display.
#   - select_sound/sound_volume, the in-game map editor ("edit" console
#     command and its own bindings.txt) - genuine dev tools, not bound in
#     the shipped bindings.txt either.
#   - real looping ambient/terrain noise (animation.py's LoopNoise/
#     RepeatNoise) - see lib/sound.py. (2027-01-01: one-shot gameplay
#     events - attacks/hits/construction/deaths/alerts - DO now get real
#     stereo panning and distance falloff via k.audio.pool; only the
#     continuous-loop case above and per-sound volume on positional sounds
#     are still simplified - see lib/sound.py's module docstring.)
#
# Known gap: Klango's own key input may intercept some of the keys below
# before this program ever sees them (F5/F6 are documented Klango-wide
# volume keys; Alt+F4 is likely intercepted by Windows itself) - see
# klango_keys.py's module docstring for the full list of uncertain
# bindings and their fallbacks.

import math
import queue
import re
import threading
import time

from . import config
from . import msgparts as mp
from . import parameters
from .clientgameentity import EntityView, SquareView
from .clientgamefocus import Zoom
from .clientgameorder import OrderTypeView, nb2msg_f, update_orders_list
from .clienthelp import help_msg
from .clientmedia import modify_volume, play_sequence, sounds, voice
from .clientmenu import Menu, input_string
from .definitions import VIRTUAL_TIME_INTERVAL, style
from . import klango_bridge as kb
from .klango_keys import KEY_BINDINGS
from .lib import sound
from .lib.log import exception, warning
from .lib.msgs import eval_msg_and_volume, nb2msg
from .lib.nofloat import PRECISION
from .lib.sound import angle, distance, psounds, stereo
from .worldroom import Square

# minimal interval (in seconds) between 2 sounds
ALERT_LIMIT = 0.5
EVENT_LIMIT = 3

BEEP_SOUND = mp.BEEP[0]
POSITIONAL_BEEP_SOUND = mp.POSITIONAL_BEEP[0]


def direction_to_msgpart(o):
    o = round(o / 45) * 45
    while o >= 360:
        o -= 360
    while o < 0:
        o += 360
    if o == 0:
        return mp.EAST
    elif o == 45:
        return mp.NORTHEAST
    elif o == 90:
        return mp.NORTH
    elif o == 135:
        return mp.NORTHWEST
    elif o == 180:
        return mp.WEST
    elif o == 225:
        return mp.SOUTHWEST
    elif o == 270:
        return mp.SOUTH
    elif o == 315:
        return mp.SOUTHEAST


def _remove_duplicates(l):
    m = []
    for i in l:
        if i not in m:
            m.append(i)
    return m


class GameInterface:

    last_virtual_time = 0
    x = y = o = 0
    place = None
    collision_debug = None
    shortcut_mode = False
    zoom_mode = False
    zoom = None
    target = None
    order = None
    immersion = False
    follow_mode = False
    waiting_for_world_update = False
    already_asked_to_quit = False
    forced_quit = False
    _editor = False  # kept only so cmd_cmd's "h"/generic passthrough reads sanely
    _bell_enabled = False
    _previous_nb_minutes = 0
    _must_play_tick = False
    _average_turn_duration = 0
    _previous_update_time = None
    previous_animation = 0
    previous_unit_attacked_alert = None
    previous_scout_info = None
    previous_units_alert = None
    previous_squares_alert = None
    previous_group = None
    _previous_order = None
    _previous_compass = None
    _previous_resources = None
    _previous_available_food = 0
    _previous_used_food = 0

    def __init__(self, server, speed=None):
        self.speed = speed or config.speed
        self.server = server
        self.auto = None
        server.interface = self
        self.alert_squares = {}
        self.dobjets = {}
        self.group = []
        self.lost_units = []
        self.neutralized_units = []
        self.new_enemy_units = []
        self.previous_menus = {}
        self.scout_info = set()
        self._known_resource_places = set()
        self.memory = ()
        self.perception = ()
        psounds.listener = self
        voice.silent_flush()
        self._srv_queue = queue.Queue()
        self.scouted_squares = ()
        self.scouted_before_squares = ()
        self.next_update = time.time()
        self.end_loop = False

    # --- contract used by game.py / worldclient.py (kept close to the
    # previous minimal stand-in, which already worked) ---

    @property
    def player(self):
        try:
            return self.server.player
        except Exception:
            return None

    @property
    def world(self):
        return self.server.player.world

    _square_width = None

    @property
    def square_width(self):
        if self._square_width is None:
            self._square_width = self.world.square_width / 1000.0
        return self._square_width

    def queue_srv_event(self, *e):
        self._srv_queue.put(e)

    def _process_srv_events(self):
        while not self._srv_queue.empty():
            e = self._srv_queue.get()
            fn = getattr(self, "srv_" + e[0], None)
            if fn is not None:
                try:
                    fn(*e[1:])
                except Exception:
                    exception("error processing server event %s", e[0])

    def srv_event(self, o, e):
        try:
            if (
                hasattr(self, "next_update")
                and time.time() > self.next_update + EVENT_LIMIT
            ):
                return
            EntityView(self, o).notify(e)
        except Exception:
            exception("problem during srv_event")

    def srv_msg(self, s):
        voice.info(*eval_msg_and_volume(s))

    def srv_voice_important(self, s):
        voice.confirmation(*eval_msg_and_volume(s))

    def srv_speed(self, s):
        self.speed = float(s)

    def srv_sequence(self, parts):
        play_sequence(parts)

    def srv_quit(self):
        voice.silent_flush()
        sound.stop()
        self.end_loop = True

    def srv_alert(self, s):
        id_place, snd = s.split(",")
        place = self.player.get_object_by_id(int(id_place))
        self.launch_alert(place, int(snd))

    def launch_alert(self, place, snd):
        # Klango bridge patch: no real stereo minimap panning (see
        # lib/sound.py) - play the alert sound non-positionally.
        psounds.play_stereo(snd, limit=ALERT_LIMIT)

    def distance(self, o):
        return distance(self.x, self.y, o.x, o.y)

    # --- world tick pump (the part that already worked - kept) ---

    def _time_to_ask_for_next_update(self):
        return not self.waiting_for_world_update and time.time() >= self.next_update

    def _ask_for_update(self):
        for player, order in self.server.get_orders():
            self.world.queue_command(player, order)
        self.world.queue_command(None, self.world.update)
        self.waiting_for_world_update = True
        interval = VIRTUAL_TIME_INTERVAL / 1000.0 / self.speed
        self.next_update = time.time() + interval

    def _record_update_time(self):
        interval = VIRTUAL_TIME_INTERVAL / 1000.0 / min(10.0, self.speed)
        nb_samples = max(1.0, 1.0 / interval)
        if self._previous_update_time is None:
            turn_duration = interval
        else:
            turn_duration = time.time() - self._previous_update_time
        self._average_turn_duration = (
            self._average_turn_duration * (nb_samples - 1) + turn_duration
        ) / nb_samples
        self._previous_update_time = time.time()

    def _get_tps(self):
        try:
            return 1 / self._average_turn_duration
        except ZeroDivisionError:
            return 100

    @property
    def real_speed(self):
        return self._get_relative_speed()

    def _get_relative_speed(self):
        normal_speed_tps = 1 / (VIRTUAL_TIME_INTERVAL / 1000.0)
        return self._get_tps() / normal_speed_tps

    def _play_tick(self):
        psounds.play_stereo(POSITIONAL_BEEP_SOUND, vol=0.1)

    def srv_voila(self, t, memory, perception, scouted_squares, scouted_before_squares, collision_debug):
        self.last_virtual_time = float(t) / 1000.0
        self.waiting_for_world_update = False

        self.memory = memory
        self.perception = perception
        self.scouted_squares = scouted_squares
        self.scouted_before_squares = scouted_before_squares
        self.collision_debug = collision_debug

        self.send_resource_alerts_if_needed()
        if self.previous_menus == {}:
            self.send_menu_alerts_if_needed()
        self.units_alert_if_needed()
        self.squares_alert_if_needed()
        self.scout_info_if_needed()

        self.update_fog_of_war()
        self.update_group()

        if self._bell_enabled:
            self._eventually_play_bell()
        if self._must_play_tick:
            self._play_tick()
        self._record_update_time()

    def _eventually_play_bell(self):
        nb_minutes = int(self.last_virtual_time / 60)
        if self._previous_nb_minutes != nb_minutes:
            psounds.play_stereo(POSITIONAL_BEEP_SOUND)
            self._previous_nb_minutes = nb_minutes

    def cmd_toggle_talking_clock(self):
        self._bell_enabled = not self._bell_enabled
        if self._bell_enabled:
            voice.item(mp.BELL + mp.IS_NOW_ON)
            self._previous_nb_minutes = int(self.last_virtual_time / 60)
        else:
            voice.item(mp.BELL + mp.IS_NOW_OFF)

    def cmd_say_time(self):
        m, s = divmod(int(self.last_virtual_time), 60)
        voice.item(
            nb2msg(m)
            + mp.MINUTES
            + nb2msg(s)
            + mp.SECONDS
            + mp.COMMA
            + mp.SPEED
            + ["%.1f" % self._get_relative_speed()]
        )

    # --- per-frame animation (footsteps/noise/hp - see
    # clientgameentity.py for what's simplified) ---

    def _animate_objects(self):
        if time.time() >= self.previous_animation + parameters.d.get("animation_delay", 0.1):
            try:
                self.set_obs_pos()
            except Exception:
                exception("couldn't set user interface position")
            for o in list(self.dobjets.values()):
                try:
                    o.animate()
                except Exception:
                    exception("couldn't animate object")
            self.previous_animation = time.time()

    def set_obs_pos(self):
        if self.place is None:
            if self.units():
                self._select_and_say_square(self.units(sort=True)[0].place)
        self._follow_if_needed()
        if self.immersion and self.group and self.group[0] in self.dobjets:
            self.x = self.dobjets[self.group[0]].x
            self.y = self.dobjets[self.group[0]].y
            self.o = self.dobjets[self.group[0]].o
        elif self.zoom_mode:
            self.x, self.y = self.zoom.obs_pos()
        else:
            xc, yc = self.coords_in_map(self.place)
            x = self.square_width * (xc + 0.5)
            y = self.square_width * (yc + 1 / 8.0)
            if (x, y) != (self.x, self.y):
                k = min(
                    (time.time() - self.previous_animation)
                    * parameters.d.get("observer_reactivity", 1000),
                    1,
                )
                self.x += (x - self.x) * k
                self.y += (y - self.y) * k
        if not self.immersion:
            self.o = 90
        psounds.update()

    # --- select target ---

    def _priority(self, o):
        p = 10
        if self.an_order_requiring_a_target_is_selected:
            if self.order.cls.keyword == "build" and o.is_a_building_land:
                p = 0.5 if o.is_an_exit else 0
        else:
            if self.player.is_an_enemy(o):
                p = 0.5
            elif o.qty > 0:
                p = 1 + o.resource_type / 100.0
            elif o.is_repairable and o.hp < o.hp_max:
                p = 2
            elif o.is_a_building_land:
                p = 3
            elif hasattr(o, "other_side"):
                p = 4
        return [p, len(o.title), self.distance(o)]

    def is_visible(self, o):
        if self.zoom_mode and not self.zoom.contains(o):
            return False
        if not o.is_in(self.place) or not o.title:
            return False
        if self.immersion:
            if o.id in self.group:
                return False
            else:
                a = angle(self.x, self.y, o.x, o.y, self.o)
                return math.cos(a) > math.cos(math.radians(95))
        if o.is_an_exit and o.is_blocked():
            return False
        return True

    def is_selectable(self, o):
        return self.is_visible(o)

    def _object_choices(self, inc, types):
        choices = []
        for o in list(self.dobjets.values()):
            if self.is_selectable(o) and (
                not types
                or getattr(o, "type_name", None) in types
                or "useful" in types
                and o.is_a_useful_target()
            ):
                choices.append(o)
        choices.sort(key=self._priority)
        if inc == -1:
            choices.reverse()
        return choices

    def say_target(self):
        d = self.target.positional_description
        if self.an_order_requiring_a_target_is_selected:
            d += mp.COMMA + self.order.title
        voice.item(mp.POSITIONAL_BEEP + d)

    def cmd_examine(self):
        if self.target:
            self.say_target()
        elif self.zoom_mode:
            self.zoom.say()
        else:
            self.say_square(self.place)

    def _next_choice(self, choice, choices):
        sel = 0
        try:
            sel = choices.index(choice) + 1
        except ValueError:
            pass
        if sel >= len(choices):
            sel = 0
        return choices[sel]

    def cmd_select_target(self, inc, *types):
        inc = int(inc)
        choices = self._object_choices(inc, types)
        if choices:
            self.target = self._next_choice(self.target, choices)
            self.say_target()
        else:
            voice.item(mp.NOTHING)
            self.target = None

    # --- misc ---

    def cmd_objectives(self):
        msg = []
        if self.world.objective:
            msg += mp.OBJECTIVE + self.world.objective + mp.PERIOD
        if self.player.objectives:
            msg += mp.OBJECTIVE + mp.COMMA
            for o in list(self.player.objectives.values()):
                msg += o.description + mp.COMMA
        voice.item(msg)

    def cmd_toggle_cheatmode(self):
        if self.server.allow_cheatmode:
            self.server.write_line("toggle_cheatmode")
            if self.player.cheatmode:
                voice.item(mp.CHEATMODE + mp.IS_NOW_OFF)
            else:
                voice.item(mp.CHEATMODE + mp.IS_NOW_ON)
        else:
            voice.item(mp.BEEP)

    def _execute_command(self, cmd):
        # Klango bridge patch: upstream's map-editor branches ("edit",
        # "te ", "st ", "at", "sm") and the display-only "dti" toggle are
        # dropped - genuine dev tools, see module docstring.
        if cmd.startswith("s "):
            self.speed = float(cmd.split(" ")[1])
            self.next_update = time.time()
        elif cmd == "p":
            if self.speed >= 1:
                self.speed /= 10000.0
            else:
                self.speed *= 10000.0
                self.next_update = time.time()
        elif cmd == "m":
            for u in self.player.units:
                u.mana_regen *= 1000
        elif cmd == "h":
            voice.item(
                [
                    "p: pause/unpause, s: set speed, r: get 1000 resources, "
                    "t: get all techs, m: infinite mana, a: add units, v: instant victory"
                ]
            )
        elif cmd == "r":
            self.player.resources = [n + 1000 * PRECISION for n in self.player.resources]
        elif cmd == "t":
            self.player.has = lambda x: True
        elif cmd:
            cmd = re.sub("^a ", "add_units %s " % getattr(self.place, "name", ""), cmd)
            cmd = re.sub("^v$", "victory", cmd)
            self.server.write_line("cmd " + cmd)

    def cmd_cmd(self, *split_cmd):
        if self.server.allow_cheatmode:
            self._execute_command(" ".join(split_cmd))
        else:
            voice.item(mp.BEEP)

    def cmd_console(self):
        if self.server.allow_cheatmode:
            cmd = input_string(
                msg=mp.ENTER_COMMAND,
                pattern="^[a-zA-Z0-9 .,'@#$%^&*()_+-=?!]$",
                spell=False,
            )
            if cmd is None:
                return
            self._execute_command(cmd)
        else:
            voice.item(mp.BEEP)

    def cmd_reload_parameters(self):
        parameters.load()
        sounds.update_volumes()

    def _next_player(self, player):
        players = self.world.players
        index = (players.index(player) + 1) % len(players)
        return players[index]

    def cmd_change_player(self):
        if self.server.allow_cheatmode:
            new_player = self._next_player(self.player)
            new_player.client.login, self.server.player.client.login = (
                self.server.player.client.login,
                new_player.client.login,
            )
            self.server.player.client = new_player.client
            self.server.player = new_player
            self.server.player.client = self.server
            self.update_fog_of_war()
            voice.item(mp.YOU_ARE + self.player.name)
        else:
            voice.item(mp.BEEP)

    def cmd_volume(self, incr=1):
        modify_volume(int(incr))

    def cmd_history_previous(self):
        voice.previous()

    def cmd_history_stop(self):
        voice.say_next()

    def cmd_history_next(self):
        voice.say_next(history_only=True)

    def is_admin(self):
        try:
            return self.player.world.players[0] is self.player
        except Exception:
            warning("couldn't be sure if this client is the admin of the game")
            return True

    def cmd_say(self):
        msg = input_string(msg=mp.ENTER_MESSAGE, pattern="^[a-zA-Z0-9 .,'@#$%^&*()_+=?!]$", spell=False)
        if not msg:
            return
        voice.confirmation([self.player.client.login] + mp.SAYS + [msg])
        self.server.write_line("say %s" % msg)

    def cmd_say_players(self):
        msg = []
        for p in self.world.players:
            msg += p.name + mp.COMMA
        voice.item(msg)

    def cmd_gamemenu(self):
        voice.silent_flush()
        sound.stop()
        menu = Menu(mp.MENU)
        menu.append(mp.CANCEL_GAME, self.gm_quit)
        if self.is_admin():
            menu.append(mp.SET_SPEED_TO_SLOW, self.gm_slow_speed)
            menu.append(mp.SET_SPEED_TO_NORMAL, self.gm_normal_speed)
            menu.append(mp.SET_SPEED_TO_FAST, self.gm_fast_speed)
            menu.append(mp.SET_SPEED_TO_FAST + nb2msg(4), self.gm_very_fast_speed)
        if self.can_save():
            menu.append(mp.SAVE, self.gm_save)
        menu.append(mp.CONTINUE_GAME, None)
        menu.run()

    def gm_quit(self):
        if not self.already_asked_to_quit:
            self.next_update = time.time()
            self.server.write_line("quit")
            self.already_asked_to_quit = True
        else:
            self.srv_quit()
            self.forced_quit = True

    def _set_speed(self, speed):
        self.server.write_line("speed %s" % speed)

    def gm_slow_speed(self):
        self._set_speed(0.5)

    def gm_normal_speed(self):
        self._set_speed(1.0)

    def gm_fast_speed(self):
        self._set_speed(2.0)

    def gm_very_fast_speed(self):
        self._set_speed(4.0)

    def can_save(self):
        return hasattr(self.server, "save_game")

    def gm_save(self):
        try:
            self.server.save_game()
            voice.info(mp.OK)
        except Exception:
            exception("save game failed")
            voice.alert(mp.BEEP)

    def cmd_escape(self):
        if self.order:
            voice.item(mp.CANCEL)
            self.order = None
        elif self.immersion:
            self.toggle_immersion()
        elif self.zoom_mode:
            self.cmd_toggle_zoom()
        elif self.target:
            self._select_and_say_square(self.place)

    def cmd_immersion(self):
        if not self.immersion:
            self.toggle_immersion()

    def toggle_immersion(self):
        self.immersion = not self.immersion
        if self.immersion:
            self.cmd_unit_status()
            voice.item(mp.FIRST_PERSON_MODE)
        else:
            voice.item(mp.MAP_MODE)
        self.follow_mode = self.immersion

    def cmd_rotate_left(self):
        if self.group:
            self.dobjets[self.group[0]].o += 45
            self.o += 45
            self.say_compass()

    def cmd_rotate_right(self):
        if self.group:
            self.dobjets[self.group[0]].o -= 45
            self.o -= 45
            self.say_compass()

    def say_compass(self):
        compass = direction_to_msgpart(self.o)
        if compass != self._previous_compass:
            voice.item(compass)
            self._previous_compass = compass

    def cmd_help(self, incr):
        voice.item(help_msg("game", int(incr)))

    # --- fog of war / entities ---

    def _delete_object(self, _id):
        self.dobjets[_id].stop()
        del self.dobjets[_id]
        if _id in self.group:
            self.group.remove(_id)

    def _must_report_resource(self, m):
        if getattr(m, "resource_type", None) is not None and m.place not in self._known_resource_places:
            self._known_resource_places.add(m.place)
            return True

    def update_fog_of_war(self):
        for m in self.memory:
            if m.id in self.dobjets and not self.dobjets[m.id].is_memory:
                self._delete_object(m.id)
            if m.id not in self.dobjets:
                self.dobjets[m.id] = EntityView(self, m)
                if self.target and m.id == self.target.id:
                    self.target = self.dobjets[m.id]
                if self._must_report_resource(m):
                    self.scout_info.add(m.place)
            else:
                self.dobjets[m.id].model = m
        for m in self.perception:
            if m.id not in self.dobjets:
                if self.player.is_an_enemy(m):
                    self.new_enemy_units.append([EntityView(self, m).short_title, m.place])
                if self._must_report_resource(m):
                    self.scout_info.add(m.place)
            elif self.dobjets[m.id].is_memory:
                self._delete_object(m.id)
            if m.id not in self.dobjets:
                self.dobjets[m.id] = EntityView(self, m)
                if self.target and m.id == self.target.id:
                    self.target = self.dobjets[m.id]
            else:
                self.dobjets[m.id].model = m

        pm = {o.id for o in self.memory}
        pm.update(o.id for o in self.perception)
        for i in list(self.dobjets.keys()):
            if i in pm:
                continue
            self._delete_object(i)
            if self.target and i == self.target.id:
                self.target = None

    def direction_to_msg(self, o):
        x, y = self.place_xy
        d = distance(x, y, o.x, o.y)
        if d < self.square_width / 3 / 2:
            return mp.AT_THE_CENTER
        direction = math.degrees(angle(x, y, o.x, o.y, 0))
        mp_direction = direction_to_msgpart(direction)
        if mp_direction == mp.EAST:
            return mp.TO_THE_EAST
        if mp_direction == mp.WEST:
            return mp.TO_THE_WEST
        return mp.TO_THE + mp_direction

    # --- menu monitor ---

    def _get_relevant_menu(self, menu):
        _m = menu[:]
        for x in [
            "stop", "cancel_training", "cancel_upgrading", "cancel_building",
            "mode_offensive", "mode_defensive", "load", "load_all", "unload", "unload_all",
        ]:
            if x in _m:
                _m.remove(x)
        return _m

    def _menu_has_increased(self, type_name, menu):
        for i in self._get_relevant_menu(menu):
            if i not in self.previous_menus[type_name]:
                return True
        return False

    def _remember_menu(self, type_name, menu):
        for i in self._get_relevant_menu(menu):
            if i not in self.previous_menus[type_name]:
                self.previous_menus[type_name].append(i)

    def _send_menu_alert_if_needed(self, type_name, menu, title):
        if type_name not in self.previous_menus:
            self.previous_menus[type_name] = []
        elif self._menu_has_increased(type_name, menu):
            voice.info(mp.MENU_OF + title + mp.CHANGED)
        self._remember_menu(type_name, menu)

    def send_menu_alerts_if_needed(self):
        if "menu_changed" not in config.verbosity:
            return
        done = []
        for u in self.player.units:
            u = EntityView(self, u)
            if u.type_name not in done:
                self._send_menu_alert_if_needed(u.type_name, u.strict_menu, u.short_title)
                done.append(u.type_name)

    def summary(self, group, brief=False):
        types = _remove_duplicates(group)
        if brief and len(types) > 2:
            return nb2msg(len(group))
        result = []
        for t in types:
            if t == types[-1] and len(types) > 1:
                result += mp.AND
            elif t != types[0]:
                result += mp.COMMA
            result += nb2msg(group.count(t)) + t
        return result

    def place_summary(self, place, me=True, zoom=None, brief=False):
        enemies, allies, units, resources = [], [], [], []
        for obj in list(self.dobjets.values()):
            if not obj.is_in(place):
                continue
            if zoom and not zoom.contains(obj):
                continue
            if not obj.short_title:
                continue
            if self.player.is_an_enemy(obj.model):
                enemies.append(obj.short_title)
            if obj.model.player in self.player.allied and obj.model.player is not self.player:
                allies.append(obj.short_title)
            if obj.model.player is self.player:
                units.append(obj.short_title)
            if getattr(obj.model, "resource_type", None) is not None:
                resources.append(obj.short_title)
        result = []
        if enemies:
            result += mp.COMMA + self.summary(enemies, brief=brief) + mp.ENEMY
        if me and allies:
            result += mp.COMMA + self.summary(allies) + mp.ALLY
        if me and units:
            result += mp.COMMA + self.summary(units)
        if resources and (not enemies or not brief):
            result += mp.COMMA + self.summary(resources)
        return result

    def say_group(self, prefix=[]):
        self.update_group()
        if len(self.group) == 1:
            u = self.dobjets[self.group[0]]
            voice.item(prefix + mp.YOU_CONTROL + u.ext_title + u.orders_txt)
        elif len(self.group) > 1:
            orders = [self.dobjets[x].orders_txt for x in self.group if x in self.dobjets]
            titles = [self.dobjets[x].short_title for x in self.group if x in self.dobjets]
            if len(_remove_duplicates(orders)) == 1:
                voice.item(prefix + mp.COMMA + mp.YOU_CONTROL + self.summary(titles) + mp.COMMA + orders[0])
            else:
                msg = prefix + mp.COMMA + mp.YOU_CONTROL + self.summary(titles)
                if len(_remove_duplicates(titles)) == 1:
                    msg += mp.COMMA + self.summary(orders)
                voice.item(msg)
        else:
            voice.item(prefix + mp.COMMA + mp.NO_UNIT_CONTROLLED)

    def tell_enemies_in_square(self, place):
        enemies = [x.short_title for x in list(self.dobjets.values()) if x.is_in(place) and self.player.is_an_enemy(x.model)]
        if enemies:
            voice.info(self.summary(enemies, brief=True) + mp.ENEMY + mp.AT + place.title)

    def units_alert(self, units, msg_end, brief=True):
        places = {x[1] for x in units if x[1] is not None}
        for place in places:
            units_in_place = [x[0] for x in units if x[1] is place]
            s = self.summary(units_in_place, brief=brief)
            if s:
                voice.info(s + msg_end + mp.AT + place.title)
        while units:
            units.pop()

    def scout_info_if_needed(self):
        if "scout_info" not in config.verbosity:
            return
        if self.scout_info and (self.previous_scout_info is None or time.time() > self.previous_scout_info + 10):
            for place in self.scout_info:
                s = self.place_summary(place, me=False, brief=True)
                if s:
                    voice.info(s + mp.AT + place.title)
            self.scout_info = set()
            self.previous_scout_info = time.time()

    def units_alert_if_needed(self, place=None):
        if (self.neutralized_units or self.lost_units or self.new_enemy_units) and (
            self.previous_units_alert is None or time.time() > self.previous_units_alert + 10
        ):
            self.units_alert(self.neutralized_units, mp.NEUTRALIZED, brief=False)
            self.units_alert(self.lost_units, mp.LOST)
            self.units_alert(self.new_enemy_units, mp.ENEMY)
            if place:
                self.tell_enemies_in_square(place)
            self.previous_units_alert = time.time()

    def squares_alert_if_needed(self):
        if self.alert_squares and (self.previous_squares_alert is None or time.time() > self.previous_squares_alert + 10):
            titles = sorted([sq.title for sq, t in list(self.alert_squares.items()) if time.time() < t + 5])
            if len(titles) > 1:
                titles.insert(-1, mp.AND)
            if titles:
                voice.info(sum(titles, mp.ALERT + mp.AT))
                self.previous_squares_alert = time.time()
            self.alert_squares = {}

    def send_resource_alerts_if_needed(self):
        from .clientgamenews import must_be_said

        if self._previous_resources is None:
            self._previous_resources = self.resources[:]
        for i, r in enumerate(self.resources):
            r = int(r)
            if r != self._previous_resources[i]:
                self._previous_resources[i] = r
                if "resources" in config.verbosity and must_be_said(r):
                    self.send_msg_if_playing(
                        nb2msg(r) + style.get("parameters", "resource_%s_title" % i),
                        update_type="resource_%s" % i,
                    )
        if (
            self.available_food != self._previous_available_food
            or self.used_food > self._previous_used_food
            or self.used_food < self._previous_used_food == self.available_food
        ):
            if "food" in config.verbosity and 0 <= self.available_food - self.used_food <= self.available_food * 0.20:
                self.send_msg_if_playing(
                    nb2msg_f(self.available_food) + style.get("parameters", "food_title") + mp.TO + nb2msg(self.used_food),
                    update_type="food",
                )
            self._previous_available_food = self.available_food
            self._previous_used_food = self.used_food

    def send_msg_if_playing(self, msg, update_type=None):
        if self.last_virtual_time != 0:
            voice.info(msg, expiration_delay=1.5, update_type=update_type)

    # --- orders ---

    @property
    def ui_target(self):
        if self.target is not None:
            return self.target
        if self.zoom_mode:
            return self.zoom
        return self.place

    def send_order(self, order, target, args):
        from .lib import group

        queue_order = int("queue_order" in args)
        imperative = int("imperative" in args)
        if order in ("default", "join_group"):
            g = self.group
        else:
            g = [uid for uid in self.group if order in self.dobjets[uid].menu]
        if g != self.previous_group:
            self.server.write_line("control " + group.encode(g))
            self.previous_group = g[:]
        if target is not None:
            order = f"{order} {target}"
        self.server.write_line("order {} {} {}".format(queue_order, imperative, order))

    def cmd_validate(self, *args):
        if not self.group:
            voice.item(mp.NO_UNIT_CONTROLLED)
        elif self.order is None:
            self.cmd_command_unit()
        elif self.an_order_not_requiring_a_target_is_selected:
            self.send_order(self.order.encode, None, args)
            voice.item(self.order.title)
            self._previous_order = self.order
        elif self.an_order_requiring_a_target_is_selected:
            if self.order not in self.orders():
                psounds.play_stereo(BEEP_SOUND)
            elif self.ui_target.id is not None:
                self.send_order(self.order.encode, self.ui_target.id, args)
                voice.item(self.order.title + self.ui_target.title)
                self._previous_order = self.order
        self.order = None

    def _say_default_confirmation(self):
        msgs = []
        for u in self.group:
            if u in self.dobjets:
                u = self.dobjets[u]
                order = u.model.get_default_order(self.ui_target.id)
                if order is not None:
                    msg = OrderTypeView(order, u).title + self.ui_target.title
                    if msg not in msgs:
                        msgs.append(msg)
        confirmation = []
        for msg in msgs:
            confirmation += msg + mp.COMMA
        voice.item(confirmation if confirmation else mp.BEEP)

    def cmd_default(self, *args):
        if not self.group:
            voice.item(mp.NO_UNIT_CONTROLLED)
        elif self.ui_target.id is not None:
            self.send_order("default", self.ui_target.id, args)
            self._say_default_confirmation()
        self.order = None

    def cmd_unit_status(self):
        if self.group:
            place_title = self.dobjets[self.group[0]].place.title
        else:
            place_title = getattr(self.place, "title", [])
        self.say_group(place_title)
        if self.group:
            self.follow_mode = True
            self._follow_if_needed()

    def cmd_unit_hp_status(self):
        if len(self.group) == 1:
            u = self.dobjets[self.group[0]]
            voice.item(u.description)

    @property
    def _group_head(self):
        return min(self.group, key=lambda u: self.dobjets[u].distance_to_goal)

    def _follow_if_needed(self):
        self.update_group()
        if self.follow_mode and self.group and not self.an_order_requiring_a_target_is_selected:
            if self.zoom_mode:
                if not self.zoom.contains(self.dobjets[self._group_head]):
                    self.zoom.move_to(self.dobjets[self._group_head])
                    self.zoom.say()
            elif not self.dobjets[self._group_head].is_in(self.place):
                self.move_to_square(self.dobjets[self._group_head].place)
                voice.item(self.place.title)
                if self.immersion:
                    self.target = None

    def units(self, even_if_no_menu=True, sort=False):
        def short_title_and_number(o):
            return (o.short_title, o.number)

        result = [
            self.dobjets[u.id]
            for u in self.player.allied_control_units
            if (
                even_if_no_menu
                or u.can_train
                or u.can_upgrade_to
                or u.orders
                or u.basic_abilities
                or u.id in self.dobjets
                and self.dobjets[u.id].menu
            )
            and not getattr(u, "is_inside", False)
            and u.id in self.dobjets
        ]
        if sort:
            result.sort(key=short_title_and_number)
        return result

    def update_group(self):
        self.group = [
            u
            for u in self.group
            if u in self.dobjets
            and (self.dobjets[u].player is self.player or self.dobjets[u].player in self.player.allied_control)
        ]

    def _regroup(self, portion, types, local, idle, unused__even_if_no_menu):
        self.update_group()
        if self.group:
            initial_unit = self.dobjets[self.group[0]]
            local_place = self.place if initial_unit.is_in(self.place) else initial_unit.place
            if not types:
                types = []
                for _id in self.group:
                    if self.dobjets[_id].type_name not in types:
                        types.append(self.dobjets[_id].type_name)
            self.group = []
            units = self.units()
            for t in types:
                m = [
                    x.id
                    for x in units
                    if x.type_name == t
                    and (
                        not local
                        or self.zoom_mode
                        and self.zoom.contains(x)
                        or not self.zoom_mode
                        and x.is_in(local_place)
                    )
                    and (not idle or not x.orders)
                ]
                self.group += m[: len(m) // portion]
            if initial_unit.id not in self.group and initial_unit.type_name in types:
                if self.group:
                    self.group.pop()
                self.group.append(initial_unit.id)
        self.say_group()

    def cmd_group(self, portion, *args):
        self._regroup(int(portion), *self._arrange(args))

    def cmd_ungroup(self):
        if len(self.group) > 1:
            self.group = [self.group[0]]
        self.say_group()

    def command_unit(self, unit, silent=False):
        if not silent:
            voice.item(unit.ext_title + unit.orders_txt + mp.AWAITING_YOUR_ORDERS)
        self.group = [unit.id]

    def cmd_command_unit(self):
        if self.target in self.units():
            self.command_unit(self.target)

    def _select_unit(self, inc, types, local, idle, even_if_no_menu, silent=False):
        units = self.units(even_if_no_menu=even_if_no_menu, sort=True)
        if types:
            units = [x for x in units if x.type_name in types]
        if local:
            units = [x for x in units if self.zoom.contains(x)] if self.zoom_mode else [x for x in units if x.is_in(self.place)]
        if idle:
            units = [x for x in units if not x.orders]
        if not units:
            self.group = []
            return
        sel = -1
        for i, u in enumerate(units):
            if u.id in self.group:
                sel = i
                break
        sel += inc
        if sel < 0:
            sel = len(units) - 1
        if sel >= len(units):
            sel = 0
        self.command_unit(units[sel], silent=silent)
        self.order = None

    def _arrange(self, args):
        local = "local" in args
        idle = "idle" in args
        even_if_no_menu = "even_if_no_menu" in args
        keyboard_types = [x for x in args if x not in ("local", "idle", "even_if_no_menu")]
        types = [x for x in style.classnames() if style.has(x, "keyboard") and style.get(x, "keyboard")[0] in keyboard_types]
        if keyboard_types and not types:
            types = [None]
        return types, local, idle, even_if_no_menu

    def cmd_select_unit(self, inc, *args):
        self._select_unit(int(inc), *self._arrange(args))

    def cmd_select_units(self, *args):
        self._select_unit(1, *(list(self._arrange(args)) + [True]))
        self._regroup(1, *self._arrange(args))

    def cmd_set_group(self, name, *args):
        self.send_order("reset_group", name, args)
        self.send_order("join_group", name, args)

    def cmd_append_group(self, name, *args):
        self.send_order("join_group", name, args)

    def cmd_recall_group(self, name, *args):
        if name in self.player.groups:
            self.group = [u.id for u in self.player.groups[name]]
        else:
            self.group = []
        self.say_group()

    def orders(self, inactive_only=False, inactive_included=False):
        if inactive_included:
            menu_type, ok = "menu", (lambda o, u: True)
        elif inactive_only:
            menu_type, ok = "menu", (lambda o, u: o not in u.strict_menu)
        else:
            menu_type, ok = "strict_menu", (lambda o, u: True)
        menu, done = [], []
        for u in self.group:
            if u in self.dobjets:
                u = self.dobjets[u]
                for o in getattr(u, menu_type):
                    if o not in done and ok(o, u):
                        menu.append(OrderTypeView(o, u))
                        done.append(o)
        menu.sort(key=lambda x: x.index)
        return menu

    @property
    def an_order_not_requiring_a_target_is_selected(self):
        return self.order and self.order.nb_args == 0

    @property
    def an_order_requiring_a_target_is_selected(self):
        return self.order and self.order.nb_args

    def _select_order(self, order, help=True):
        self.order = order
        msg = self.order.title + mp.COMMA + self.order.full_comment
        if help:
            msg += mp.COMMA + (mp.CONFIRM if self.order.nb_args == 0 else mp.SELECT_TARGET_AND_CONFIRM)
        voice.item(msg)

    def cmd_select_order(self, inc, *args):
        inc = int(inc)
        orders = self.orders(inactive_only="inactive_only" in args, inactive_included="inactive_included" in args)
        if not orders:
            voice.item(mp.NOTHING)
            self.order = None
            return
        if self.order is None:
            index = -1
        else:
            try:
                index = orders.index(self.order)
            except ValueError:
                index = -1
        index += inc
        if index < 0:
            index = len(orders) - 1
        elif index >= len(orders):
            index = 0
        self._select_order(orders[index], help="inactive_only" not in args)

    def _execute_order_shortcut(self, ch):
        for o in self.orders():
            if o.shortcut == ch:
                self._select_order(o)
                if o.nb_args == 0:
                    self.cmd_validate()
                return
        voice.item(mp.BEEP)

    def cmd_order_shortcut(self):
        if self.group:
            msg = []
            for o in self.orders():
                shortcut = o.shortcut
                if shortcut:
                    msg += [str(shortcut)] + o.title + mp.COMMA
            if msg:
                self.shortcut_mode = True
                voice.item(msg)
                return
        voice.item(mp.BEEP)

    def cmd_do_again(self, *args):
        if self._previous_order is not None and self.group:
            self._select_order(self._previous_order)
            if "now" in args and self.order.nb_args == 0:
                args = [a for a in args if a in ("queue_order", "imperative")]
                self.cmd_validate(*args)

    # --- select square ---

    @property
    def place_xy(self):
        return self.place.x / 1000.0, self.place.y / 1000.0

    @property
    def xcmax(self):
        return self.world.nb_columns - 1

    @property
    def ycmax(self):
        return self.world.nb_lines - 1

    def coords_in_map(self, square):
        if square is not None:
            return square.col, square.row
        return -1, -1

    def move_to_square(self, square):
        if square.__class__.__name__ == "Inside":
            square = square.outside
        if self.place is not square and self.coords_in_map(square) != (-1, -1):
            self.place = square
            if parameters.d.get("silence_previous_square", True):
                self._silence_square()

    def _silence_square(self):
        for o in list(self.dobjets.values()):
            if not o.is_in(self.place):
                o.stop()
        sound.stop(stop_voice_too=False)

    def _square_terrain(self, place):
        result = []
        t = place.type_name
        if t:
            title = style.get(t, "title")
            if title:
                result += mp.COMMA + title
        if place.high_ground:
            result += mp.COMMA + mp.PLATEAU
        return result

    def square_postfix(self, place):
        postfix = []
        if place in self.scouted_squares:
            postfix += self._square_terrain(place)
        elif place in self.scouted_before_squares:
            postfix += self._square_terrain(place)
            postfix += mp.COMMA + mp.IN_THE_FOG
        else:
            postfix += mp.COMMA + mp.UNKNOWN
        return postfix

    def say_square(self, place, prefix=[]):
        if place is None:
            return
        postfix = self.square_postfix(place)
        voice.item(prefix + place.title + postfix + self.place_summary(place))

    def _select_and_say_square(self, square, prefix=[]):
        self.move_to_square(square)
        self.target = None
        self.say_square(square, prefix)
        self.follow_mode = False

    def _compute_move(self, dxc, dyc):
        xc, yc = self.coords_in_map(self.place)
        xc += dxc
        if xc < 0:
            xc = self.xcmax
        if xc > self.xcmax:
            xc = 0
        yc += dyc
        if yc < 0:
            yc = self.ycmax
        if yc > self.ycmax:
            yc = 0
        return self.world.grid[(xc, yc)]

    @property
    def _shouldnt_collide(self):
        for x in self.group:
            if x in self.dobjets and self.dobjets[x].airground_type == "air":
                return True
        if self.order and self.order.nb_args and self.order.target_shouldnt_collide:
            return True

    def _get_prefix_and_collision(self, new_square, dxc, dyc):
        if new_square is self.place:
            return style.get("parameters", "no_path_in_this_direction"), True
        if (
            self.place not in self.scouted_before_squares
            or (self.place.is_water or new_square.is_water) and self.place.height == new_square.height
            or self._shouldnt_collide
        ):
            return [], False
        exits = [
            o
            for o in list(self.dobjets.values())
            if o.is_in(self.place) and self.is_selectable(o) and o.is_an_exit and not o.is_blocked(self.player)
        ]
        prefix, collision = style.get("parameters", "no_path_in_this_direction"), True
        xc, yc = self.coords_in_map(self.place)
        x, y = (xc + 0.5) * self.square_width, (yc + 0.5) * self.square_width
        for o in exits:
            if (dxc == 1 and o.x > x) or (dxc == -1 and o.x < x) or (dyc == 1 and o.y > y) or (dyc == -1 and o.y < y):
                prefix = o.when_moving_through if parameters.d.get("play_movement_sound", True) else []
                collision = False
                break
        return prefix, collision

    def cmd_select_square(self, dxc, dyc, *args):
        dxc, dyc = int(dxc), int(dyc)
        no_collision = "no_collision" in args
        if self.immersion:
            if (dxc, dyc) == (-1, 0):
                self.cmd_rotate_left()
            elif (dxc, dyc) == (1, 0):
                self.cmd_rotate_right()
        elif self.zoom_mode:
            self.zoom.move(dxc, dyc)
            self.zoom.select()
            self.zoom.say()
        elif self.place is not None:
            if int(math.copysign(dxc + dyc, 1)) > 1:
                step = (int(math.copysign(1, dxc)), 0) if dxc else (0, int(math.copysign(1, dyc)))
                prefixes = []
                for _ in range(int(math.copysign(dxc + dyc, 1))):
                    new_square = self._compute_move(*step)
                    prefix, collision = self._get_prefix_and_collision(new_square, *step)
                    if not no_collision:
                        prefixes += prefix
                    if not collision or no_collision:
                        self.move_to_square(new_square)
                    else:
                        break
                self._select_and_say_square(self.place, prefixes)
            elif no_collision:
                self.move_to_square(self._compute_move(dxc, dyc))
                self._select_and_say_square(self.place)
            else:
                new_square = self._compute_move(dxc, dyc)
                prefix, collision = self._get_prefix_and_collision(new_square, dxc, dyc)
                if not collision:
                    self.move_to_square(new_square)
                self._select_and_say_square(self.place, prefix)

    def _select_square_from_list(self, increment, squares):
        squares = [s for s in squares if isinstance(s, Square)]
        if squares:
            if self.immersion:
                self.toggle_immersion()
            if self.zoom_mode:
                self.cmd_toggle_zoom()
            _squares = list(squares)
            if isinstance(self.place, Square) and self.place not in _squares:
                _squares.append(self.place)
            if self.player.units:
                u = self.player.units[0]
                _squares.sort(key=lambda s: distance(s.x, s.y, u.x, u.y))
            try:
                index = _squares.index(self.place) + int(increment)
            except ValueError:
                index = 0
            if index < 0:
                index = len(_squares) - 1
            elif index == len(_squares):
                index = 0
            self._select_and_say_square(_squares[index])
        else:
            voice.item(mp.NOTHING)

    def cmd_select_scouted_square(self, increment):
        self._select_square_from_list(increment, self.scouted_squares)

    def cmd_select_conflict_square(self, increment):
        enemy_units = [o for o in list(self.dobjets.values()) if o.player and o.player.player_is_an_enemy(self.player)]
        conflict_squares = []
        for u in enemy_units:
            if u.place not in conflict_squares:
                conflict_squares.append(u.place)
        self._select_square_from_list(increment, conflict_squares)

    def cmd_select_unknown_square(self, increment):
        unknown_squares = [p for p in self.player.world.squares if p not in self.scouted_before_squares]
        self._select_square_from_list(increment, unknown_squares)

    def cmd_select_resource_square(self, increment):
        resource_squares = []
        for o in list(self.dobjets.values()):
            if getattr(o, "resource_type", None) is not None and o.place not in resource_squares:
                resource_squares.append(o.place)
        self._select_square_from_list(increment, resource_squares)

    def cmd_toggle_zoom(self):
        if not self.place:
            return
        self.zoom_mode = not self.zoom_mode
        if self.zoom_mode:
            self.zoom = Zoom(self)
            self.target = None
            self.zoom.say(prefix=mp.ZOOM + mp.IS_NOW_ON + mp.COMMA)
        else:
            self._select_and_say_square(self.place, prefix=mp.ZOOM + mp.IS_NOW_OFF + mp.COMMA)

    # --- resources ---

    @property
    def resources(self):
        return [int(x / PRECISION) for x in self.player.resources]

    @property
    def available_food(self):
        return self.player.available_food

    @property
    def used_food(self):
        return self.player.used_food

    def cmd_resource_status(self, resource_type):
        resource_type = int(resource_type)
        try:
            voice.item(nb2msg(self.resources[resource_type]) + style.get("parameters", "resource_%s_title" % resource_type))
        except IndexError:
            voice.item(mp.BEEP)

    def cmd_food_status(self):
        voice.item(nb2msg_f(self.available_food) + style.get("parameters", "food_title") + mp.TO + nb2msg(self.used_food))

    # --- input dispatch (Klango-native, replaces upstream's pygame
    # Bindings/bindings.txt loader - see klango_keys.py) ---

    def _build_bindings(self):
        self._bindings = []
        for klango_key, name, args in KEY_BINDINGS:
            method = getattr(self, "cmd_" + name, None)
            if method is None:
                warning("klango_game: no cmd_%s (check klango_keys.py)", name)
                continue
            self._bindings.append((klango_key, method, args))

    def _dispatch_input(self, i):
        if self.shortcut_mode:
            if i.any_pressed():
                self.shortcut_mode = False
                chars = getattr(i, "chars", "") or ""
                if chars:
                    self._execute_order_shortcut(chars[0])
                else:
                    voice.item(mp.BEEP)
            return
        for klango_key, method, args in self._bindings:
            try:
                pressed = i.key_just_pressed(klango_key)
            except Exception:
                continue  # unknown key name on this Klango build - skip, don't crash the game
            if pressed:
                try:
                    method(*args)
                except Exception:
                    exception("error running command for key %s", klango_key)

    # --- main loop: Klango foreground takeover (see module docstring for
    # why app.loop() instead of a channels=1 screen) ---

    def _tick(self):
        try:
            self.server.update()
            if self._time_to_ask_for_next_update() and self.server.orders_are_ready():
                self._ask_for_update()
            self._animate_objects()
            if self.auto:
                if self.auto[0].run(self):
                    del self.auto[0]
            self._process_srv_events()
        except Exception:
            exception("error in klango_game tick")

    def _step(self, i, mitem):
        self._tick()
        if not self.end_loop:
            self._dispatch_input(i)
        return self.end_loop, None

    def run_game(self, game, new=True):
        self._build_bindings()
        world_thread = threading.Thread(target=game.world.loop, daemon=True)
        world_thread.start()

        update_orders_list()
        if new:
            game.pre_run()
            if game.world.objective:
                voice.confirmation(mp.OBJECTIVE + game.world.objective)

        app = kb.APP
        self.end_loop = False
        self.next_update = time.time()
        if app is not None:
            app.loop(self._step)
        else:
            while not self.end_loop:
                self._tick()
                time.sleep(0.02)

        game._record_stats(game.world)
        game.post_run()
        game.world.stop()
