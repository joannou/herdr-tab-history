#!/usr/bin/env python3
"""Back and forward through the herdr tabs you have been on, as a browser keeps them.

A herdr plugin: herdr-plugin.toml beside this names what herdr runs, and when.
  record    on every tab.focused: your keys, a sidebar click, a focus from the CLI, a close
  forget    on every tab.closed
  back      from a key bound to joannou.tab-history.back
  forward   from a key bound to joannou.tab-history.forward
  list      from a key bound to joannou.tab-history.list: opens the history as a popup
  picker    what that popup runs: pick a tab, Enter goes there
  reset     at server start, so the list never names a tab from before a restart;
            it starts on the tab herdr opens on
  show      the list, for a person: python3 tab_history.py show

The list and its cursor work as a browser's: back and forward move the cursor, picking
from the popup moves it too (as a browser's history menu does), and a move made from the
middle drops what lay ahead of it. Two things are herdr's, not this plugin's: its focus
events do not say which client moved, so every attached client shares one list; and a
step focuses over herdr's socket, which moves every attached client. herdr's own
`last_pane` key is the one-step toggle without either limit.

Standard library only, and no herdr CLI: herdr starts this on every tab change, so it
has to be up and done in milliseconds.
"""
import fcntl
import json
import os
import socket
import sys

CAP = 100  # entries kept: a step back past a hundred tabs is not a step back
PLUGIN_ID = "joannou.tab-history"
STATE_FILE = "history.json"
LIST_PANE = "list"  # the manifest's [[panes]] id


def state_dir():
    """herdr hands its plugins a state dir; by hand (`show`) it is the same path, worked out."""
    given = os.environ.get("HERDR_PLUGIN_STATE_DIR")
    if given:
        return given
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "herdr", "plugins", PLUGIN_ID)


def socket_path():
    return os.environ.get("HERDR_SOCKET_PATH") or os.path.expanduser("~/.config/herdr/herdr.sock")


def rpc(method, params, timeout=2.0):
    """One request over herdr's socket: its reply, or None when herdr can't be reached."""
    rid = f"{PLUGIN_ID}:{method}:{os.getpid()}"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(socket_path())
            s.sendall((json.dumps({"id": rid, "method": method, "params": params}) + "\n").encode())
            buf, reply = b"", None
            while not reply or reply.get("id") != rid:
                while b"\n" not in buf:
                    chunk = s.recv(65536)
                    if not chunk:
                        return None
                    buf += chunk
                line, buf = buf.split(b"\n", 1)
                reply = json.loads(line)
            return reply
    except (OSError, ValueError):
        return None


def current_tab():
    """The tab herdr counts as focused: the focused workspace's active tab."""
    reply = rpc("workspace.list", {}) or {}
    for ws in (reply.get("result") or {}).get("workspaces") or []:
        if ws.get("focused"):
            return ws.get("active_tab_id")
    return None


def tab_names():
    """{tab_id: name} for every open tab. A tab in another workspace than the focused one
    is named `workspace · tab`, since two workspaces can each have a tab called `main`."""
    tabs = ((rpc("tab.list", {}) or {}).get("result") or {}).get("tabs") or []
    workspaces = ((rpc("workspace.list", {}) or {}).get("result") or {}).get("workspaces") or []
    ws_label = {w.get("workspace_id"): w.get("label") or w.get("workspace_id") for w in workspaces}
    here = next((w.get("workspace_id") for w in workspaces if w.get("focused")), None)
    names = {}
    for t in tabs:
        name = t.get("label") or t["tab_id"]
        if len(ws_label) > 1 and t.get("workspace_id") != here:
            name = f"{ws_label.get(t.get('workspace_id'), t.get('workspace_id'))} · {name}"
        names[t["tab_id"]] = name
    return names


class History:
    """The list and its cursor, read and written under one lock. Hooks run as separate
    processes, often several at once, so nothing reads or writes the file outside it."""

    def __enter__(self):
        d = state_dir()
        os.makedirs(d, exist_ok=True)
        self.path = os.path.join(d, STATE_FILE)
        self._lock = open(self.path + ".lock", "a")
        fcntl.flock(self._lock, fcntl.LOCK_EX)
        try:
            with open(self.path) as f:
                saved = json.load(f)
            self.entries = [t for t in saved["entries"] if isinstance(t, str) and t]
            self.cursor = int(saved["cursor"])
        except (OSError, ValueError, KeyError, TypeError):
            self.entries, self.cursor = [], -1
        if not -1 <= self.cursor < len(self.entries):
            self.cursor = len(self.entries) - 1
        self._read = (list(self.entries), self.cursor)
        return self

    def __exit__(self, kind, *_):
        try:
            if kind is None and (self.entries, self.cursor) != self._read:
                tmp = f"{self.path}.{os.getpid()}.tmp"
                with open(tmp, "w") as f:
                    json.dump({"entries": self.entries, "cursor": self.cursor}, f)
                os.replace(tmp, self.path)
        finally:
            fcntl.flock(self._lock, fcntl.LOCK_UN)
            self._lock.close()


def squeezed(entries, cursor, drop=None):
    """`entries` without `drop` and without one tab twice in a row, and where `cursor`
    lands in it: on the same entry, else the last kept one before it (-1: none)."""
    out, at = [], -1
    for i, tab in enumerate(entries):
        if tab != drop and (not out or out[-1] != tab):
            out.append(tab)
        if i == cursor:
            at = len(out) - 1
    return out, at


def record(event_tab=None):
    """A tab was focused. Write down where herdr is NOW rather than the event's tab:
    hooks are separate processes and can finish out of order, and the current focus is
    the one thing a late hook cannot get wrong. A tab already under the cursor is a step
    of ours landing, or a focus that went nowhere."""
    tab = current_tab() or event_tab
    if not tab:
        return
    with History() as h:
        if 0 <= h.cursor < len(h.entries) and h.entries[h.cursor] == tab:
            return
        h.entries = (h.entries[:h.cursor + 1] + [tab])[-CAP:]
        h.cursor = len(h.entries) - 1


def forget(tab):
    """A tab closed: out of the list, wherever it stood."""
    with History() as h:
        h.entries, h.cursor = squeezed(h.entries, h.cursor, drop=tab)


def land(where):
    """Put the cursor on the entry `where(history)` names and focus its tab. Answers
    ("ok", tab), ("end", None) past either end, ("gone", tab) for a tab that closed
    without its tab.closed reaching us (dropped from the list), or ("failed", tab) when
    herdr didn't answer (the cursor goes back where it was).
    The cursor moves BEFORE the focus, so the tab.focused that follows finds it already
    there instead of writing the move down a second time."""
    with History() as h:
        i = where(h)
        if not 0 <= i < len(h.entries):
            return "end", None
        came_from, target = h.cursor, h.entries[i]
        h.cursor = i
    reply = rpc("tab.focus", {"tab_id": target})
    if reply and "error" not in reply:
        return "ok", target
    gone = bool(reply) and (reply.get("error") or {}).get("code") == "tab_not_found"
    with History() as h:
        ours = h.cursor == i and i < len(h.entries) and h.entries[i] == target
        if ours and gone:
            h.entries, h.cursor = squeezed(h.entries, came_from, drop=target)
        elif ours:
            h.cursor = came_from
    return ("gone" if ours and gone else "failed"), target


def step(d):
    """Back (-1) or forward (+1): the tab it focused, or None at the end of the list.
    A tab found gone is dropped, and the step goes on past it."""
    while True:
        status, tab = land(lambda h: h.cursor + d)
        if status == "ok":
            return tab
        if status != "gone":
            return None


def goto(i):
    """The popup's pick: entry `i` becomes the current place, as a pick from a browser's
    history menu does, so the way forward stays. The tab it focused, or None."""
    status, tab = land(lambda h: i)
    return tab if status == "ok" else None


# ── the popup ───────────────────────────────────────────────────────────────
def listing(entries, cursor, open_tabs):
    """What the popup lists: each open tab once, newest first, as (entry index, tab id).
    A tab stands at its latest place in the history, except the one you are on, which
    stands where the cursor is, so the rows read like the history around you."""
    here = entries[cursor] if 0 <= cursor < len(entries) else None
    seen, rows = set(), []
    for i in range(len(entries) - 1, -1, -1):
        tab = entries[i]
        if tab in seen or tab not in open_tabs:
            continue
        if tab == here and i != cursor:
            continue          # it is listed at the cursor instead
        seen.add(tab)
        rows.append((i, tab))
    return rows


def first_choice(rows, cursor):
    """The row the popup opens on: the tab you were on before this one, so Enter alone is
    one step back; at the start of the history, the next one forward."""
    at = next((n for n, (i, _) in enumerate(rows) if i == cursor), None)
    if at is None:
        return 0
    if at + 1 < len(rows):
        return at + 1
    return max(at - 1, 0)


UP = ("k", "KEY_UP", "\x10")        # ctrl-p too
DOWN = ("j", "KEY_DOWN", "\x0e")    # ctrl-n too
GO = ("\n", "\r", "KEY_ENTER", "l", "KEY_RIGHT")
CLOSE = ("\x1b", "q", "h", "KEY_LEFT")


def keypress(choice, key, count):
    """One key in the popup: ("move", row), ("go", row) or ("close", None)."""
    if key in UP:
        return "move", max(choice - 1, 0)
    if key in DOWN:
        return "move", min(choice + 1, count - 1)
    if key in ("g", "KEY_HOME"):
        return "move", 0
    if key in ("G", "KEY_END"):
        return "move", count - 1
    if key in GO:
        return "go", choice
    if key in CLOSE:
        return "close", None
    if key.isdigit() and 1 <= int(key) <= min(count, 9):
        return "go", int(key) - 1
    return "move", choice


# The keys, in herdr's own words and glyphs, as its settings writes its hints: dim, at the
# foot, two spaces apart ("↑↓ select", "↵ apply", "esc close"). herdr puts the title,
# "tab history" from the manifest, on the popup's border.
# Two spaces after ↵ and ⎋ (escape): the terminal gives each one cell and fonts draw them
# two wide, so one space left each touching its word. herdr itself writes "esc".
HINT = " ↑↓ select  ↵  go  ⎋  close"
HINT_ASCII = " up/down select  enter go  esc close"
ROW = " {number} {mark} {name}"  # a row: its digit, ▶ on the tab you're on, the tab


def popup_size(rows, names):
    """Wide enough for the hint and the longest row, a cell spare at each side, and
    herdr's border: herdr shrinks it to fit a screen narrower than that."""
    widest = max((len(names.get(t, t)) for _, t in rows), default=len("no tab history yet"))
    inner = max(len(HINT), len(ROW.format(number=1, mark="▶", name="")) + widest) + 2
    return {"width": min(inner + 2, 100), "height": min(max(len(rows), 1) + 4, 30)}


def open_list():
    """The `list` key: ask herdr to open the popup, sized to what it will show."""
    with History() as h:
        entries, cursor = list(h.entries), h.cursor
    names = tab_names()
    rows = listing(entries, cursor, set(names))
    rpc("plugin.pane.open", {"plugin_id": PLUGIN_ID, "entrypoint": LIST_PANE,
                             "placement": "popup", **popup_size(rows, names)})


def picker():
    """The popup itself: the history newest first, the one you are on marked, the one
    before it chosen. ↑↓ or j/k select, ↵ or a digit goes, esc or q closes."""
    import curses
    import locale

    os.environ.setdefault("ESCDELAY", "25")      # Esc closes at once, not after a second
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    utf8 = "UTF-8" in (locale.getpreferredencoding(False) or "").upper()
    with History() as h:
        entries, cursor = list(h.entries), h.cursor
    names = tab_names()
    rows = listing(entries, cursor, set(names))
    here_mark = "▶" if utf8 else ">"

    def run(scr):
        curses.curs_set(0)
        scr.keypad(True)
        choice = first_choice(rows, cursor)
        while True:
            scr.erase()
            height, width = scr.getmaxyx()
            if not rows:
                scr.addnstr(0, 1, "no tab history yet", max(width - 2, 0))
            shown = max(height - 2, 1)          # the rows, then a blank line and the hint
            top = min(max(choice - shown + 1, 0), max(len(rows) - shown, 0))
            for line, n in enumerate(range(top, min(top + shown, len(rows)))):
                i, tab = rows[n]
                text = ROW.format(number=n + 1 if n < 9 else " ",
                                  mark=here_mark if i == cursor else " ",
                                  name=names.get(tab, tab))
                attr = curses.A_REVERSE if n == choice else curses.A_NORMAL
                scr.addnstr(line, 0, text.ljust(width), max(width - 1, 0), attr)
            scr.addnstr(height - 1, 0, HINT if utf8 else HINT_ASCII, max(width - 1, 0),
                        curses.A_DIM)
            scr.refresh()
            key = scr.getkey()
            what, choice = keypress(choice, key, len(rows)) if rows else ("close", None)
            if what == "go":
                return rows[choice][0]
            if what == "close":
                return None

    chosen = curses.wrapper(run)
    if chosen is not None:
        goto(chosen)


def show():
    names = tab_names()
    with History() as h:
        entries, cursor = list(h.entries), h.cursor
    if not entries:
        print("no tab history yet")
        return
    for i, tab in enumerate(entries):
        name = names.get(tab, f"{tab} (closed)") if names else tab
        print(f"{'▶' if i == cursor else ' '} {name}")


def event_tab():
    """The tab an event hook was run for, from the event herdr hands it."""
    try:
        event = json.loads(os.environ.get("HERDR_PLUGIN_EVENT_JSON") or "{}")
    except ValueError:
        return None
    return ((event.get("data") or {}) if isinstance(event, dict) else {}).get("tab_id")


USAGE = "usage: tab_history.py back | forward | list | show | picker | record | forget | reset"


def main(argv):
    verb = argv[1] if len(argv) > 1 else "show"
    if verb == "record":
        record(event_tab())
    elif verb == "forget":
        tab = event_tab()
        if tab:
            forget(tab)
    elif verb in ("back", "forward"):
        step(-1 if verb == "back" else 1)
    elif verb == "list":
        open_list()
    elif verb == "picker":
        picker()
    elif verb == "reset":
        here = current_tab()
        with History() as h:
            h.entries, h.cursor = ([here], 0) if here else ([], -1)
    elif verb == "show":
        show()
    elif verb in ("-h", "--help", "help"):
        print(USAGE)
    else:
        print(USAGE, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
