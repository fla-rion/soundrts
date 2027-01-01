# clientmenu.py - Klango bridge replacement for upstream SoundRTS's
# clientmenu.py (pygame-drawn text menu + raw keyboard text entry).
#
# Kept API-compatible with the parts of the upstream `Menu` class and
# `input_string` function that the vendored, unchanged files actually use
# (clientmain-derived menu code, clientservermenu.py's _ServerMenu and its
# subclasses, game.py's TrainingMenu-style helpers): `Menu(title, choices,
# remember=None)`, `.append(label, action, desc=None)`, `.choices` as a
# mutable list of [label_parts, action, desc_parts] lists, `.title`
# reassignable to a raw message-parts list, `.update_menu(other)`, `.run()`
# (show once), `.loop()` (show repeatedly until CLOSE_MENU or Escape), and
# subclassing (clientservermenu.py does `class _ServerMenu(Menu)`).
#
# Rendering uses app._dialogSelectTextFromList (documented, 1-based index
# or None on Escape) rather than a hand-built modalDialog({"type":
# "collection"}) spec, since the exact return shape of a bare collection
# dialog wasn't verified against a real Klango run - see the final report.

from . import klango_bridge as kb

CLOSE_MENU = object()


def _action_result_closes(result):
    return result is CLOSE_MENU


def _run_action(action):
    """Invoke one menu action. Returns whatever the action returns (often
    None; CLOSE_MENU signals an enclosing .loop() to stop)."""
    if action is None or action is CLOSE_MENU:
        return None
    if isinstance(action, tuple):
        fn, *args = action
        return fn(*args)
    if callable(action):
        return action()
    # Klango bridge patch: upstream's campaign.py passes plain objects with
    # a .run() method as menu actions (Campaign, Chapter - e.g.
    # `menu.append(mp.CONTINUE, self._next())` in campaign.py's
    # MissionChapter._run_victory_menu), relying on whatever upstream's
    # real Menu dispatch does for non-callables. campaign.py is vendored
    # unchanged, so support that pattern here instead of patching it there.
    run = getattr(action, "run", None)
    if callable(run):
        return run()
    return None


class Menu:
    def __init__(self, title=None, choices=None, remember=None, default_choice_index=None):
        self.title = title if title is not None else []
        self.choices = []
        if choices:
            for c in choices:
                if len(c) == 2:
                    label, action = c
                    desc = None
                else:
                    label, action, desc = c
                self.append(label, action, desc)
        self.remember = remember  # not implemented (no persisted cursor position)
        # Klango bridge patch: upstream's default_choice_index is 0-based
        # (picks the initially-highlighted item before the user has moved
        # the cursor at all - e.g. "Normal speed" pre-selected in the game
        # speed submenu). app._dialogSelectTextFromList's own `current`
        # is 1-based (same convention as its return value - see
        # resolve_choice's docstring elsewhere in this port), so +1 below.
        self.default_choice_index = default_choice_index

    def append(self, label, action, desc=None):
        if isinstance(label, str):
            label = [label]
        self.choices.append([list(label), action, list(desc) if desc else []])

    def update_menu(self, other):
        self.title = other.title
        self.choices = other.choices

    def _label_text(self, entry):
        label_txt = kb.resolve_text(entry[0]) or "?"
        desc_txt = kb.resolve_text(entry[2]) if entry[2] else ""
        return f"{label_txt} - {desc_txt}" if desc_txt else label_txt

    def _show_once(self):
        """Show the dialog, run the chosen action. Returns (ran, result):
        ran=False if the user escaped without choosing anything."""
        app = kb.APP
        if app is None or not self.choices:
            return False, None
        title_txt = kb.resolve_text(self.title) or "SoundRTS"
        labels = [self._label_text(c) for c in self.choices]
        current = (
            self.default_choice_index + 1
            if self.default_choice_index is not None
            else 1
        )
        choice = app._dialogSelectTextFromList(title_txt, labels, current_idx=current)
        if choice is None:
            return False, None
        if isinstance(choice, (tuple, list)) and choice:
            choice = choice[0]
        if not isinstance(choice, int) or not (1 <= choice <= len(self.choices)):
            return False, None
        action = self.choices[choice - 1][1]
        return True, _run_action(action)

    def run(self):
        """Show the menu once; run the chosen action; return."""
        self._show_once()

    def loop(self):
        """Show the menu repeatedly until an action returns CLOSE_MENU or
        the user escapes."""
        while True:
            ran, result = self._show_once()
            if not ran or _action_result_closes(result):
                return

    def step(self):
        """Klango bridge patch: clientservermenu.py's _ServerMenu.loop()
        (vendored unchanged from upstream) has ITS OWN while-loop - it
        doesn't call Menu.loop() above at all - that polls the network
        (_process_available_server_lines), then calls self.step(), then
        sleeps 0.01s, repeating until end_loop. Upstream's real step() is
        a non-blocking single pygame-frame update (poll input, redraw,
        return immediately whether or not anything was chosen yet) - so
        the network keeps getting polled every ~10ms even while the menu
        sits there unanswered. Klango's dialogs are blocking
        (app._dialogSelectTextFromList waits for a choice or Escape), so
        true non-blocking polling isn't possible here; this is a best-
        effort equivalent instead - show the current choices once
        (blocking) and run whatever gets chosen. Newly-arrived server
        events (e.g. "update_menu" -> update_menu(make_menu())) still take
        effect, just only between dialogs - the NEXT time step() runs
        after the current one returns - not while one is already open."""
        self._show_once()


def input_string(msg=None, pattern=None, spell=True):
    """Klango bridge for upstream input_string(list_of_message_parts,
    pattern, spell=True). `pattern` (a regex used upstream to restrict
    characters as they are typed, spoken letter by letter) is not enforced
    here - Klango's own text field is used as-is. Returns the text, or
    None/"" like upstream (None on Escape)."""
    app = kb.APP
    if app is None:
        return None
    title_txt = kb.resolve_text(msg) if msg else "SoundRTS"
    result = app.modalDialog(
        {
            "type": "form",
            "returnusername": True,
            "fields": [{"type": "editline", "title": title_txt, "user": "v"}],
        }
    )
    if not result or result == "cancel":
        return None
    return result.get("v") if isinstance(result, dict) else result
