# clientgameentity.py - ported from upstream almost unchanged (EntityView/
# SquareView are mostly pure logic: title/description/menu text building).
# Klango bridge patches, all marked below:
#   - no `import pygame` / no pygame.Color (color()/corrected_color() were
#     display-only, used by clientgamegridview.py which isn't ported)
#   - `sounds.get_sound(key)` calls removed: lib/sound.py's psounds here
#     takes the raw sound-number KEY directly and resolves/plays it itself
#     (see lib/sound.py's module docstring) - calling the real
#     sounds.get_sound() would construct a pygame.mixer.Sound, which
#     raises without pygame.mixer ever being initialized (deliberately
#     never done, see clientmedia.py)
#   - update_noise(): real best-effort implementation (not a no-op, despite
#     earlier notes here) - see its own docstring below for exactly what it
#     does and why; no looping ambient/terrain noise either way (see
#     lib/sound.py's module docstring)

import math
import random
import re
import time

from . import config, parameters
from . import msgparts as mp
from .clientgamenews import must_be_said
from .clientgameorder import get_orders_list, substitute_args
from .clientmedia import sounds, voice
from .definitions import style
from .lib.log import exception, warning
from .lib.msgs import nb2msg
from .lib.nofloat import PRECISION
from .lib.sound import distance, psounds, angle
from .worldunit import BuildingSite

FOOTSTEP_LIMIT = 0.1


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


def compute_title(type_name):
    t = style.get(type_name, "title")
    if t is None:
        return []
    else:
        return [int(x) for x in t]


def _order_title_msg(order, interface, nb=1):
    if order.is_deferred:
        result = style.get("messages", "production_deferred")
    else:
        result = []
    result += style.get(order.keyword, "title")
    if order.type is not None:
        t = style.get(order.type.type_name, "title")
        if nb != 1:
            t = nb2msg(nb) + t
        result = substitute_args(result, [t])
    if hasattr(order, "targets"):  # patrol
        for t in getattr(order, "targets"):
            result += EntityView(interface, t).title + mp.COMMA
    elif order.target is not None:
        if order.keyword == "build_phase_two":
            result += style.get(order.target.type.type_name, "title")
        else:
            result += EntityView(interface, order.target).title
    return mp.COMMA + result


class SquareView:
    def __init__(self, interface, model):
        self.interface = interface
        self.model = model

    def __getattr__(self, name):
        v = getattr(self.model, name)
        if name in ["x", "y"]:
            v /= 1000.0
        return v

    @property
    def fow(self):
        return self.model not in self.interface.scouted_squares


class EntityView:

    next_step = None

    def __init__(self, interface, model):
        self.interface = interface
        self.model = model
        self.footstep_random = random.random() * 0.2

    @property
    def fow(self):
        return self.is_memory

    @property
    def footstep_interval(self):
        try:
            s = self.model.actual_speed
        except AttributeError:
            s = self.model.speed
        try:
            return 1000.0 / s / 2 + self.footstep_random
        except ZeroDivisionError:
            return 1000.0 * 999

    @property
    def when_moving_through(self):
        return style.get(self.model.type_name, "when_moving_through")

    @property
    def is_an_exit(self):
        return style.has(self.model.type_name, "when_moving_through")

    def is_in(self, place):
        if getattr(self, "is_inside", False):
            return self.place.outside is place
        return (
            self.place is place
            or getattr(self, "blocked_exit", None)
            and self.blocked_exit.other_side.place is place
        )

    def __getattr__(self, name):
        if name == "model":
            return
        v = getattr(self.model, name)
        if name in ["x", "y"]:
            v /= 1000.0
        elif name in ("qty", "hp", "hp_max", "mana", "mana_max"):
            v = int(v / PRECISION)
        return v

    def __getstate__(self):
        return self.__dict__

    @property
    def ext_title(self):
        try:
            return self.title + mp.AT + self.place.title
        except Exception:
            exception("problem with %s.ext_title", self.type_name)

    def _menu(self, strict=False):
        menu = []
        order_class = None
        try:
            for order_class in get_orders_list():
                menu.extend(order_class.menu(self, strict=strict))
        except Exception:
            exception("problem with %s.menu() of %s", order_class, self.type_name)
        return menu

    @property
    def menu(self):
        return self._menu()

    @property
    def strict_menu(self):
        return self._menu(strict=True)

    @property
    def orders_txt(self):
        t = []
        prev = None
        nb = 0
        for o in self.orders:
            if prev:
                if o.keyword == "train" and prev.type == o.type:
                    nb += 1
                else:
                    t += _order_title_msg(prev, self.interface, nb)
                    if o.keyword == "train":
                        prev = o
                        nb = 1
                    else:
                        t += _order_title_msg(o, self.interface)
                        prev = None
            elif o.keyword == "train":
                prev = o
                nb = 1
            else:
                t += _order_title_msg(o, self.interface)
            if o.keyword == "patrol":
                break
        if prev:
            t += _order_title_msg(prev, self.interface, nb)
        return t + mp.COMMA

    @property
    def title(self):
        if isinstance(self.model, BuildingSite):
            title = compute_title(self.type.type_name) + compute_title(
                BuildingSite.type_name
            )
        else:
            title = self.short_title[:]
        if self.player:
            if self.player == self.interface.player:
                title += nb2msg(self.number)
            else:
                if self.player in self.interface.player.allied:
                    title += mp.ALLY
                else:
                    title += mp.ENEMY
                title += mp.COMMA + self.player.name + mp.COMMA
        if self.is_memory:
            title += mp.IN_THE_FOG + mp.COMMA
            if self.speed:
                s = (self.world.time - self.time_stamp) // 1000
                m = s // 60
                if m:
                    title += nb2msg(m) + mp.MINUTES
                elif s:
                    title += nb2msg(s) + mp.SECONDS
                title += mp.COMMA
        return title

    @property
    def short_title(self):
        if self.type_name == "buildingsite":
            return compute_title(self.type.type_name) + compute_title(self.type_name)
        else:
            return compute_title(self.type_name)

    @property
    def hp_status(self):
        return nb2msg(self.hp) + mp.HITPOINTS_ON + nb2msg(self.hp_max)

    @property
    def mana_status(self):
        if self.mana_max > 0:
            return nb2msg(self.mana) + mp.MANA_POINTS_ON + nb2msg(self.mana_max)
        else:
            return []

    @property
    def upgrades_status(self):
        result = []
        for u in self.upgrades:
            result += style.get(u, "title")
        return result

    @property
    def description(self):
        d = []
        try:
            if hasattr(self, "qty") and self.qty:
                d += (
                    mp.COMMA
                    + mp.CONTAINS
                    + nb2msg(self.qty)
                    + style.get("parameters", "resource_%s_title" % self.resource_type)
                )
            if hasattr(self, "hp"):
                d += mp.COMMA + self.hp_status
            if hasattr(self, "mana"):
                d += mp.COMMA + self.mana_status
            if hasattr(self, "upgrades"):
                d += mp.COMMA + self.upgrades_status
            if getattr(self, "is_invisible", 0) or getattr(self, "is_cloaked", 0):
                d += mp.COMMA + mp.INVISIBLE
            if getattr(self, "is_a_detector", 0):
                d += mp.COMMA + mp.DETECTOR
            if getattr(self, "is_a_cloaker", 0):
                d += mp.COMMA + mp.CLOAKER
        except Exception:
            pass
        return d

    def _direction_msg(self):
        x, y = self.interface.place_xy
        d = distance(x, y, self.x, self.y)
        if d < self.interface.square_width / 3 / 2:
            return mp.AT_THE_CENTER
        direction = math.degrees(angle(x, y, self.x, self.y, 0))
        mp_direction = direction_to_msgpart(direction)
        if mp_direction == mp.EAST:
            return mp.TO_THE_EAST
        if mp_direction == mp.WEST:
            return mp.TO_THE_WEST
        return mp.TO_THE + mp_direction

    @property
    def positional_description(self):
        d = self.title
        if self.interface.immersion:
            d += mp.AT2 + nb2msg(self.interface.distance(self)) + mp.METERS
        return d + self._direction_msg() + self.description

    def is_a_useful_target(self):
        return (
            self.qty > 0
            or self.is_a_building_land
            or self.is_repairable
            and self.hp < self.hp_max
            or self.is_an_exit
        )

    def _terrain_footstep(self):
        t = self.place.type_name
        if t:
            g = style.get(t, "ground")
            if g and style.has(self.type_name, "move_on_%s" % g[0]):
                return style.get(self.type_name, "move_on_%s" % g[0])

    def footstepnoise(self):
        result = style.get(self.type_name, "move")
        if self.airground_type == "ground" and self._terrain_footstep():
            return self._terrain_footstep()
        elif self.airground_type == "ground" and len(self.place.objects) < 30:
            d_min = 9999999
            for m in self.place.objects:
                if getattr(m, "speed", 0):
                    continue
                g = style.get(m.type_name, "ground")
                if g and style.has(self.type_name, "move_on_%s" % g[0]):
                    try:
                        k = float(g[1])
                    except IndexError:
                        k = 1.0
                    try:
                        o = self.interface.dobjets[m.id]
                    except KeyError:
                        continue
                    try:
                        d = distance(o.x, o.y, self.x, self.y) / k
                    except ZeroDivisionError:
                        continue
                    if d < d_min:
                        result = style.get(self.type_name, "move_on_%s" % g[0])
                        d_min = d
        return result

    def footstep(self):
        if self.is_moving and not self.is_memory:
            if self.next_step is None:
                self.step_side = 1
                self.next_step = (
                    time.time()
                    + random.random()
                    * self.footstep_interval
                    / self.interface.real_speed
                )
            elif time.time() > self.next_step:
                if self.interface.immersion and (self.x, self.y) == (
                    self.interface.x,
                    self.interface.y,
                ):
                    v = 1 / 2.0
                else:
                    v = 1
                try:
                    self.launch_event(
                        self.footstepnoise()[self.step_side],
                        v,
                        priority=-10,
                        limit=FOOTSTEP_LIMIT,
                    )
                except IndexError:
                    pass
                self.next_step = (
                    time.time() + self.footstep_interval / self.interface.real_speed
                )
                self.step_side = 1 - self.step_side
        else:
            self.next_step = None

    def get_style(self, attr):
        st = style.get(self.type_name, attr)
        if st and st[0] == "if_me":
            if self.player in self.interface.player.allied:
                return st[1]
            else:
                return st[2]
        return st

    # Klango bridge patch: best-effort ambient "noise" playback. Upstream's
    # noise()/LoopNoise/RepeatNoise (animation.py, not ported - see
    # lib/sound.py's module docstring) track one continuously-updated sound
    # per entity, switching it only when the style key changes. Here the
    # style is re-resolved every call (animate() runs update_noise() once
    # per tick for local entities) and one of its sound numbers is handed
    # to psounds.play_loop(), which already throttles repeats (see
    # lib/sound.py's LOOP_MIN_INTERVAL) - so in practice this plays a
    # sound from the active style roughly once a second or so while that
    # style stays the same, instead of a true continuous loop. This is
    # what makes e.g. a worker audibly mining/chopping while gathering
    # (style.txt: "noise_when_exploiting_goldmine"/"..._exploiting_wood")
    # instead of staying silent - see worldunit.py's `activity` property
    # for how "exploiting_<resource>" is derived from the unit's order.
    def _get_noise_style(self):
        activity = getattr(self, "activity", None)
        if activity:
            st = self.get_style("noise_when_%s" % activity)
            if st:
                return st
        if hasattr(self, "hp"):
            try:
                if self.hp < self.hp_max / 3:
                    st = self.get_style("noise_if_very_damaged")
                    if st:
                        return st
                if self.hp < self.hp_max * 2 / 3:
                    st = self.get_style("noise_if_damaged")
                    if st:
                        return st
            except (TypeError, ZeroDivisionError):
                pass
        return self.get_style("noise")

    def update_noise(self):
        st = self._get_noise_style()
        if not st:
            return
        if st[0] in ("loop", "repeat", "ambient"):
            rest = st[1:]
        else:
            rest = st
        numbers = [x for x in rest if re.match(r"^[0-9]+$", str(x))]
        if not numbers:
            return
        psounds.play_loop(random.choice(numbers))

    @property
    def is_local(self):
        return (
            self.place is self.interface.place
            or parameters.d.get("render_nearby_objects", False)
            and self.interface.place
            and self.place in self.interface.place.neighbors
        )

    def launch_event_style(self, attr, alert=False, priority=0):
        st = self.get_style(attr)
        if not st:
            return
        s = random.choice(st)
        if alert and not self.is_local:
            self.launch_alert(s)
        else:
            self.launch_event(s, priority=priority)

    def on_use_complete(self, ability):
        st = style.get(ability, "alert")
        if not st:
            return
        s = random.choice(st)
        self.launch_alert(s)

    def animate(self):
        if self.is_local:
            self.footstep()
            self.update_noise()
            self.render_hp()

    def stop(self):
        pass  # no looping noise object to stop (see update_noise())

    previous_hp = None

    def _hp_noise(self, hp):
        return int(hp * 10 / self.hp_max)

    def render_hp_evolution(self):
        if self.previous_hp is not None:
            if self.hp < self.previous_hp or self._hp_noise(
                self.hp
            ) != self._hp_noise(self.previous_hp):
                self.launch_event_style("proportion_%s" % self._hp_noise(self.hp))
            if self.hp > self.previous_hp and self.is_healable:
                self.launch_event_style("healed")

    def render_hp(self):
        if hasattr(self, "hp"):
            if self.hp < 0:
                return
            if self.hp != self.previous_hp:
                self.render_hp_evolution()
                self.previous_hp = self.hp

    def notify(self, event_and_args):
        e_a = event_and_args.split(",")
        event = e_a[0]
        args = e_a[1:]
        if hasattr(self, "on_" + event):
            getattr(self, "on_" + event)(*args)
        else:
            self.launch_event_style(event)

    def on_collision(self):
        self.launch_event_style("blocked")

    def on_attack(self):
        self.launch_event_style("attack", alert=True)

    def on_flee(self):
        self.launch_event_style("flee", alert=True)

    def on_store(self, resource_type):
        self.launch_event_style("store_resource_%s" % resource_type)

    def on_order_ok(self):
        if self.player is not self.interface.player:
            return
        self.launch_event_style("order_ok", alert=True)

    def on_order_impossible(self, reason=None):
        if self.player is not self.interface.player:
            return
        self.launch_event_style("order_impossible", alert=True)
        if reason is not None:
            voice.info(style.get("messages", reason))

    def on_production_deferred(self):
        voice.info(style.get("messages", "production_deferred"))

    def on_win_fight(self):
        self.launch_event_style("win_fight", alert=True)
        self.interface.units_alert_if_needed()

    def on_lose_fight(self):
        self.launch_event_style("lose_fight", alert=True)
        self.interface.units_alert_if_needed(place=self.place)

    def launch_event(self, sound, volume=1, priority=0, limit=0, ambient=False):
        if self.place is self.interface.place:
            pass
        elif self.place in getattr(self.interface.place, "neighbors", []):
            priority -= 1
        else:
            return
        if self.is_memory:
            volume *= parameters.d.get("fog_of_war_factor", 0.5)
        # Klango bridge patch: pass the raw sound KEY, not
        # sounds.get_sound(sound) (would construct a pygame.mixer.Sound -
        # see module docstring).
        return psounds.play(sound, volume, self.x, self.y, priority, limit, ambient)

    def launch_alert(self, sound):
        if self.is_inside:
            place = self.place.container.place
        else:
            place = self.place
        self.interface.launch_alert(place, sound)

    def on_death_by(self, attacker_id):
        attacker = self.interface.dobjets.get(attacker_id)
        if self.player is self.interface.player:
            self.interface.lost_units.append([self.short_title, self.place])
        if getattr(attacker, "player", None) is self.interface.player:
            self.interface.neutralized_units.append([self.short_title, self.place])
        friends = [
            u for u in self.player.units if u.place is self.place and u.id != self.id
        ]
        friend_soldiers = [u for u in friends if u.menace]
        if not friend_soldiers and self.menace or not friends:
            if self.player == self.interface.player:
                self.on_lose_fight()
            if getattr(attacker, "player", None) == self.interface.player:
                attacker.on_win_fight()

    def unit_attacked_alert(self):
        self.interface.alert_squares[self.place] = time.time()
        self.interface.squares_alert_if_needed()
        if (
            self.interface.previous_unit_attacked_alert is None
            or time.time() > self.interface.previous_unit_attacked_alert + 10
        ):
            self.launch_event_style("alert", alert=True)
            self.interface.previous_unit_attacked_alert = time.time()

    def on_wounded(self, attacker_type, attacker_id, level):
        if self.player == self.interface.player:
            self.unit_attacked_alert()
        s = style.get(attacker_type, "attack_hit_level_%s" % level)
        if s is not None:
            if s:
                self.launch_event(random.choice(s))
        else:
            warning(
                "no sound found for: %s %s", attacker_type, "attack_hit_level_%s" % level
            )
        # Klango bridge patch: the grid_view attack-flash display call was
        # dropped (no grid_view/display in this port).

    def on_exhausted(self):
        self.launch_event_style("exhausted")
        if "resource_exhausted" in config.verbosity:
            voice.info(self.title + mp.EXHAUSTED)

    def on_completeness(self, s):
        self.launch_event_style("production")
        self.launch_event_style("proportion_%s" % s)

    def on_complete(self):
        if self.player is not self.interface.player:
            return
        self.launch_event_style("complete", alert=True)
        if "unit_complete" in config.verbosity and must_be_said(self.number):
            voice.info(substitute_args(self.get_style("complete_msg"), [self.title]))
        self.interface.send_menu_alerts_if_needed()

    def on_research_complete(self):
        voice.info(self.get_style("research_complete_msg"))
        self.interface.send_menu_alerts_if_needed()

    def on_added(self):
        self.launch_event_style("added", alert=True)
        if "unit_added" in config.verbosity and must_be_said(self.number):
            voice.info(substitute_args(self.get_style("added_msg"), [self.ext_title]))
