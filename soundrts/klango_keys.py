# klango_keys.py - Klango key-name translation of upstream's default
# res/ui/bindings.txt (pygame key names -> Klango's "<mod-key>" names, see
# ~/.claude/skills/klango-programs/REFERENCE.md's "Tasten" section).
# Not part of upstream SoundRTS.
#
# Format: (klango_key, cmd_method_name_without_"cmd_"_prefix, [str_args...]).
# Args are plain strings on purpose - every cmd_* method below parses them
# exactly like upstream does (int(), "x" in args, ...), so copying those
# method bodies verbatim from clientgame.py needed no change for this part.
#
# Deliberately NOT bound (see klango_game.py's module docstring for why):
# fullscreen, toggle_tick, select_sound, sound_volume, volume (HOME/END/
# KP_PLUS/KP_MINUS - Klango has its own F5/F6... see the next paragraph),
# the map editor ("edit" console command and its own bindings.txt).
#
# Known uncertain/risky mappings, flagged inline below:
#   - LCTRL/RCTRL (bare modifier tap) -> "examine": Klango's key API
#     (REFERENCE.md) has no documented way to bind a bare modifier press by
#     itself, only "<mod-key>" combos. Remapped to the unused letter "b".
#   - LALT/RALT/LSHIFT/RSHIFT (bare modifier tap) -> "history_stop": same
#     problem, and there's no good unused key to spare - dropped. History
#     navigation (F5/F6) still works; it just won't auto-stop on every
#     modifier tap the way upstream does.
#   - F5/F6 -> history_previous/history_next: PROGRAMS.md documents F5/F6
#     as Klango's OWN global volume keys. They may never reach this
#     program's input handler at all. Kept as best-effort; if they don't
#     fire, history is still reachable by letting announcements finish.
#   - ALT+F4 -> gamemenu: likely intercepted by Windows itself as
#     "close window" before Klango ever sees it. F10 and Ctrl+C are the
#     reliable alternatives for the same command.
#   - BACKSLASH, QUOTE, SEMICOLON, BACKQUOTE -> "\\", "'", ";", "`":
#     guessed literal characters; REFERENCE.md's key-name list doesn't
#     spell these out explicitly.
#   - CTRL+SPACE -> "<c-space>": guessed bracket form; REFERENCE.md shows
#     space as a bare " " with no modifier example.

SOLDIERS = ["soldier1", "soldier2", "soldier3", "soldier4", "soldier5", "soldier6", "soldier7"]

KEY_BINDINGS = [
    # examine
    ("b", "examine", []),  # stand-in for bare LCTRL/RCTRL, see module docstring
    (" ", "unit_status", []),
    ("z", "resource_status", ["0"]),
    ("x", "resource_status", ["1"]),
    ("c", "food_status", []),
    ("v", "unit_hp_status", []),

    # explore the map
    ("<up>", "select_square", ["0", "1"]),
    ("<down>", "select_square", ["0", "-1"]),
    ("<left>", "select_square", ["-1", "0"]),
    ("<right>", "select_square", ["1", "0"]),
    ("<s-up>", "select_square", ["0", "5"]),
    ("<s-down>", "select_square", ["0", "-5"]),
    ("<s-left>", "select_square", ["-5", "0"]),
    ("<s-right>", "select_square", ["5", "0"]),
    ("<c-up>", "select_square", ["0", "1", "no_collision"]),
    ("<c-down>", "select_square", ["0", "-1", "no_collision"]),
    ("<c-left>", "select_square", ["-1", "0", "no_collision"]),
    ("<c-right>", "select_square", ["1", "0", "no_collision"]),
    ("<c-s-up>", "select_square", ["0", "5", "no_collision"]),
    ("<c-s-down>", "select_square", ["0", "-5", "no_collision"]),
    ("<c-s-left>", "select_square", ["-5", "0", "no_collision"]),
    ("<c-s-right>", "select_square", ["5", "0", "no_collision"]),
    ("<pgdown>", "select_scouted_square", ["1"]),
    ("<pgup>", "select_scouted_square", ["-1"]),
    ("<c-pgdown>", "select_conflict_square", ["1"]),
    ("<c-pgup>", "select_conflict_square", ["-1"]),
    ("<a-pgdown>", "select_unknown_square", ["1"]),
    ("<a-pgup>", "select_unknown_square", ["-1"]),
    ("<s-pgdown>", "select_resource_square", ["1"]),
    ("<s-pgup>", "select_resource_square", ["-1"]),
    ("<f8>", "toggle_zoom", []),

    # select a target
    ("<tab>", "select_target", ["1"]),
    ("<s-tab>", "select_target", ["-1"]),
    ("<c-tab>", "select_target", ["1", "useful"]),
    ("<c-s-tab>", "select_target", ["-1", "useful"]),

    # give an order
    ("a", "select_order", ["1", "inactive_included"]),
    ("<s-a>", "select_order", ["-1", "inactive_included"]),
    ("<c-a>", "select_order", ["1", "inactive_only"]),
    ("<c-s-a>", "select_order", ["-1", "inactive_only"]),
    ("<a-a>", "order_shortcut", []),
    ("<enter>", "validate", []),
    ("<s-enter>", "validate", ["queue_order"]),
    ("<c-enter>", "validate", ["imperative"]),
    ("<c-s-enter>", "validate", ["imperative", "queue_order"]),
    ("<bs>", "default", []),
    ("<s-bs>", "default", ["queue_order"]),
    ("<c-bs>", "default", ["imperative"]),
    ("<c-s-bs>", "default", ["imperative", "queue_order"]),
    ("<a-r>", "do_again", []),
    ("<a-g>", "do_again", ["now"]),
    ("<s-a-g>", "do_again", ["now", "queue_order"]),

    # select one or several units for orders
    ("q", "select_unit", ["1", "local"]),
    ("<s-q>", "select_unit", ["-1", "local"]),
    ("<c-q>", "select_unit", ["1"]),
    ("<c-s-q>", "select_unit", ["-1"]),
    ("\\", "command_unit", []),
    ("w", "select_unit", ["1", "building"]),
    ("<a-w>", "select_unit", ["1", "building", "idle"]),
    ("<c-w>", "select_unit", ["1", "building", "even_if_no_menu"]),
    ("e", "select_unit", ["1", "worker"]),
    ("<a-e>", "select_unit", ["1", "worker", "idle"]),
    ("<c-a-e>", "select_units", ["worker", "idle"]),
    ("'", "select_unit", ["1", "worker", "idle"]),
    ("<c-'>", "select_units", ["worker", "idle"]),
    ("r", "select_unit", ["1", "soldier1"]),
    ("t", "select_unit", ["1", "soldier2"]),
    ("y", "select_unit", ["1", "soldier3"]),
    ("u", "select_unit", ["1", "soldier4"]),
    ("i", "select_unit", ["1", "soldier5"]),
    ("o", "select_unit", ["1", "soldier6"]),
    ("p", "select_unit", ["1", "soldier7"]),
    ("<s-w>", "select_unit", ["-1", "building"]),
    ("<s-e>", "select_unit", ["-1", "worker"]),
    ("<s-a-e>", "select_unit", ["-1", "worker", "idle"]),
    ("<s-r>", "select_unit", ["-1", "soldier1"]),
    ("<s-t>", "select_unit", ["-1", "soldier2"]),
    ("<s-y>", "select_unit", ["-1", "soldier3"]),
    ("<s-u>", "select_unit", ["-1", "soldier4"]),
    ("<s-i>", "select_unit", ["-1", "soldier5"]),
    ("<s-o>", "select_unit", ["-1", "soldier6"]),
    ("<s-p>", "select_unit", ["-1", "soldier7"]),
    ("<c-e>", "select_units", ["worker"]),
    ("<c-r>", "select_units", ["soldier1"]),
    ("<c-t>", "select_units", ["soldier2"]),
    ("<c-y>", "select_units", ["soldier3"]),
    ("<c-u>", "select_units", ["soldier4"]),
    ("<c-i>", "select_units", ["soldier5"]),
    ("<c-o>", "select_units", ["soldier6"]),
    ("<c-p>", "select_units", ["soldier7"]),
    ("<c-d>", "select_units", ["worker"]),
    ("<c-f>", "select_units", ["soldier1"]),
    ("<c-g>", "select_units", ["soldier2"]),
    ("<c-h>", "select_units", ["soldier3"]),
    ("<c-j>", "select_units", ["soldier4"]),
    ("<c-k>", "select_units", ["soldier5"]),
    ("<c-l>", "select_units", ["soldier6"]),
    ("<c-;>", "select_units", ["soldier7"]),
    ("d", "select_units", ["local", "worker"]),
    ("<a-d>", "select_units", ["worker", "local", "idle"]),
    ("<c-a-d>", "select_units", ["worker", "idle"]),
    ("f", "select_units", ["local", "soldier1"]),
    ("g", "select_units", ["local", "soldier2"]),
    ("h", "select_units", ["local", "soldier3"]),
    ("j", "select_units", ["local", "soldier4"]),
    ("k", "select_units", ["local", "soldier5"]),
    ("l", "select_units", ["local", "soldier6"]),
    (";", "select_units", ["local", "soldier7"]),
    ("s", "select_units", ["local"] + SOLDIERS),
    ("<c-s>", "select_units", SOLDIERS),
    ("<s-s>", "select_units", ["local", "worker"] + SOLDIERS),
    ("<c-s-s>", "select_units", ["worker"] + SOLDIERS),
    ("<a-s>", "select_units", ["local", "worker"] + SOLDIERS),
    ("<c-a-s>", "select_units", ["worker"] + SOLDIERS),

    # group units around already selected ones
    ("1", "group", ["1", "local"]),
    ("2", "group", ["2", "local"]),
    ("3", "group", ["3", "local"]),
    ("4", "group", ["4", "local"]),
    ("5", "group", ["5", "local"]),
    ("<c-1>", "group", ["1"]),
    ("<c-2>", "group", ["2"]),
    ("<c-3>", "group", ["3"]),
    ("<c-4>", "group", ["4"]),
    ("<c-5>", "group", ["5"]),
    ("0", "ungroup", []),

    # recallable groups
    ("6", "recall_group", ["6"]),
    ("7", "recall_group", ["7"]),
    ("8", "recall_group", ["8"]),
    ("9", "recall_group", ["9"]),
    ("<c-6>", "set_group", ["6"]),
    ("<c-7>", "set_group", ["7"]),
    ("<c-8>", "set_group", ["8"]),
    ("<c-9>", "set_group", ["9"]),
    ("<s-6>", "append_group", ["6"]),
    ("<s-7>", "append_group", ["7"]),
    ("<s-8>", "append_group", ["8"]),
    ("<s-9>", "append_group", ["9"]),

    # miscellaneous
    ("<esc>", "escape", []),
    ("<f1>", "help", ["1"]),
    ("<s-f1>", "help", ["-1"]),
    ("<f2>", "help", ["-1"]),
    ("<c-s-f2>", "toggle_cheatmode", []),
    ("<f3>", "say_time", []),
    ("<c-f3>", "toggle_talking_clock", []),
    ("<c-s-f4>", "change_player", []),
    ("<f5>", "history_previous", []),
    ("<f6>", "history_next", []),
    ("<f9>", "objectives", []),
    ("<f10>", "gamemenu", []),
    ("<c-c>", "gamemenu", []),
    ("<a-f4>", "gamemenu", []),
    ("<f11>", "say_players", []),
    ("<f7>", "say", []),
    ("<c-space>", "immersion", []),
    ("`", "console", []),
    ("<c-`>", "reload_parameters", []),
]
