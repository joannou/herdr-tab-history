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


# ── herdr's look ────────────────────────────────────────────────────────────
# herdr frames a popup in its theme's panel colour but leaves the inside to the
# terminal's own colours, so the list paints itself with herdr's palette, as herdr's
# settings list draws: rows " ▸ name ✓" on the panel colour, the chosen one in the
# accent with the panel colour as its text, bold; ✓ on the one you're on; the hint dim,
# at the foot. The five colours below are copied from herdr 0.9.3 (src/app/state.rs);
# None is the terminal's own colour, herdr's "terminal" theme.
THEMES = {
    "catppuccin": ("#89b4fa", "#181825", "#1e1e2e", "#7f849c", "#cdd6f4"),
    "catppuccin-latte": ("#1e66f5", "#eff1f5", "#e6e9ef", "#8c8fa1", "#4c4f69"),
    "terminal": (None, None, None, None, None),
    "tokyo-night": ("#7aa2f7", "#1a1b26", "#1a1b26", "#697196", "#c0caf5"),
    "tokyo-night-day": ("#2e7de9", "#e1e2e7", "#d2d3da", "#68709a", "#3760bf"),
    "dracula": ("#bd93f9", "#282a36", "#282a36", "#828cb4", "#f8f8f2"),
    "nord": ("#88c0d0", "#2e3440", "#2e3440", "#646e82", "#eceff4"),
    "gruvbox": ("#d79921", "#282828", "#282828", "#a89984", "#ebdbb2"),
    "gruvbox-light": ("#076678", "#fbf1c7", "#f2e5bc", "#7c6f64", "#3c3836"),
    "one-dark": ("#61afef", "#282c34", "#282c34", "#737a87", "#abb2bf"),
    "one-light": ("#4078f2", "#fafafa", "#f5f5f6", "#686b77", "#383a42"),
    "solarized": ("#268bd2", "#002b36", "#002b36", "#657b83", "#93a1a1"),
    "solarized-light": ("#268bd2", "#fdf6e3", "#eee8d5", "#586e75", "#657b83"),
    "kanagawa": ("#7e9cd8", "#1f1f28", "#1f1f28", "#87867d", "#dcd7ba"),
    "kanagawa-lotus": ("#4d699b", "#f2ecbc", "#d5cea3", "#8a8980", "#545464"),
    "rose-pine": ("#c4a7e7", "#191724", "#26233a", "#908caa", "#e0def4"),
    "rose-pine-dawn": ("#907aa9", "#faf4ed", "#f2e9e1", "#797593", "#464261"),
    "vesper": ("#ffc799", "#1a1a1a", "#101010", "#7e7e7e", "#ffffff"),
}
COLOURS = ("accent", "panel_bg", "surface_dim", "overlay1", "text")
ALIASES = {  # herdr's other spellings of its theme names
    "catppuccin-mocha": "catppuccin", "latte": "catppuccin-latte", "light": "catppuccin-latte",
    "tokyonight": "tokyo-night", "tokyo-day": "tokyo-night-day",
    "tokyonight-day": "tokyo-night-day", "gruvbox-dark": "gruvbox", "onedark": "one-dark",
    "onelight": "one-light", "solarized-dark": "solarized", "lotus": "kanagawa-lotus",
    "rosepine": "rose-pine", "rosepine-dawn": "rose-pine-dawn", "dawn": "rose-pine-dawn",
}


def hex_colour(value):
    """'#rrggbb' or '#rgb' as itself in full, anything else None."""
    v = str(value or "").strip().lower()
    if len(v) == 4 and v[0] == "#":
        v = "#" + "".join(c * 2 for c in v[1:])
    try:
        int(v[1:], 16)
    except ValueError:
        return None
    return v if len(v) == 7 and v[0] == "#" else None


def herdr_config():
    """herdr's config.toml, read; {} when it can't be (no file, or a Python before 3.11)."""
    path = os.environ.get("HERDR_CONFIG_PATH") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr", "config.toml")
    try:
        import tomllib
        with open(path, "rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def palette(config=None):
    """The five colours herdr's own popups use, for the theme its config names, with its
    [theme.custom] overrides, as herdr resolves them. With auto_switch on, the dark
    theme: a plugin can't see which way the host terminal leans."""
    theme = (herdr_config() if config is None else config).get("theme") or {}
    name = theme.get("dark_name") if theme.get("auto_switch") else theme.get("name")
    key = str(name or "catppuccin").lower().replace(" ", "-").replace("_", "-")
    colours = dict(zip(COLOURS, THEMES.get(ALIASES.get(key, key)) or THEMES["catppuccin"]))
    for k, v in (theme.get("custom") or {}).items():
        if k in colours and hex_colour(v):
            colours[k] = hex_colour(v)
    return colours


def sgr(fg=None, bg=None, bold=False, reverse=False):
    """The escape that sets a cell's look; None leaves the terminal's own colour."""
    codes = ["0"] + (["1"] if bold else []) + (["7"] if reverse else [])
    for lead, colour in (("38", fg), ("48", bg)):
        if colour:
            codes.append("%s;2;%d;%d;%d" % (lead, *(int(colour[i:i + 2], 16) for i in (1, 3, 5))))
    return "\x1b[" + ";".join(codes) + "m"


# The keys, in herdr's words and glyphs, as its settings writes its hints ("↑↓ select",
# "↵ apply", "esc close"), two spaces apart; ⎋ for escape, his pick, though herdr writes
# "esc". Centred. herdr puts the title, "tab history" from the manifest, on the popup's
# border, always at the left: a plugin can't move it.
HINT = "↑↓ select  ↵ go  ⎋ close"
# A row: its number (1 to 9 jump straight to it), ▸ on the chosen one, ✓ on yours.
ROW = " {number} {marker} {name}{here} "
# herdr keeps the popup's last column for itself (popup_size.rs gives the pane one column
# less than the frame holds), painted in its panel colour; the list leaves its own first
# column the same, so a highlighted row stops one column short of the frame on both sides.
INSET = 1


def row_text(n, name, chosen, here):
    return ROW.format(number=n + 1 if n < 9 else " ", marker="▸" if chosen else " ",
                      name=name, here=" ✓" if here else "")


def frame(rows, names, cursor, choice, width, height, colours):
    """The whole popup, as one string to write: each line moved to, painted and padded
    to the width, so nothing of the terminal's own background shows through."""
    accent, panel, dim, hint_fg, text = (colours[k] for k in COLOURS)
    plain, faint = sgr(text, panel), sgr(hint_fg, panel)
    chosen = sgr(panel or dim, accent, bold=True, reverse=not accent)
    bar = max(width - INSET, 0)
    lines = []
    shown = max(height - 2, 1)          # the rows, then a blank line and the hint
    top = min(max(choice - shown + 1, 0), max(len(rows) - shown, 0))
    for n in range(top, min(top + shown, len(rows))):
        i, tab = rows[n]
        line = row_text(n, names.get(tab, tab), n == choice, i == cursor)[:bar].ljust(bar)
        if n == choice:
            lines.append(plain + " " * INSET + chosen + line)
        else:                           # the number in the hint's colour, the rest as text
            lines.append(plain + " " * INSET + faint + line[:2] + plain + line[2:])
    if not rows:
        lines.append(plain + " " * INSET + " no tab history yet"[:bar].ljust(bar))
    lines += [plain + " " * width] * (height - 1 - len(lines))
    # centred across the frame's inside: this pane's width and herdr's column after it
    left = max((width + 1 - len(HINT)) // 2, 0)
    lines.append(faint + (" " * left + HINT)[:width].ljust(width))
    out = ["\x1b[?25l\x1b[?7l"]          # no cursor, and no wrap at the last cell
    for y, line in enumerate(lines[:height]):
        out.append("\x1b[%d;1H%s" % (y + 1, line))
    return "".join(out) + "\x1b[0m"


KEYS = {b"\x1b[A": "KEY_UP", b"\x1bOA": "KEY_UP", b"\x1b[B": "KEY_DOWN", b"\x1bOB": "KEY_DOWN",
        b"\x1b[C": "KEY_RIGHT", b"\x1bOC": "KEY_RIGHT", b"\x1b[D": "KEY_LEFT",
        b"\x1bOD": "KEY_LEFT", b"\x1b[H": "KEY_HOME", b"\x1b[1~": "KEY_HOME",
        b"\x1b[F": "KEY_END", b"\x1b[4~": "KEY_END", b"\r": "\n", b"\n": "\n", b"\x1b": "\x1b"}


def key_name(data):
    """The key a read from the terminal carried, in the names `keypress` takes."""
    if data in KEYS:
        return KEYS[data]
    if data.startswith(b"\x1b"):
        return "unknown"                # an escape sequence we don't use: not Esc
    return data[:1].decode("utf-8", "replace")


def popup_size(rows, names):
    """Wide enough for the longest row and for the hint with room either side, plus the
    frame and herdr's own last column: herdr shrinks it to fit a narrower screen."""
    widest = max((len(names.get(t, t)) for _, t in rows), default=len("no tab history yet"))
    pane = max(INSET + len(row_text(0, "", True, True)) + widest, len(HINT) + 3)
    return {"width": min(pane + 3, 100), "height": min(max(len(rows), 1) + 4, 30)}


def open_list():
    """The `list` key: ask herdr to open the popup, sized to what it will show."""
    with History() as h:
        entries, cursor = list(h.entries), h.cursor
    names = tab_names()
    rows = listing(entries, cursor, set(names))
    rpc("plugin.pane.open", {"plugin_id": PLUGIN_ID, "entrypoint": LIST_PANE,
                             "placement": "popup", **popup_size(rows, names)})


def picker():
    """The popup itself: the history newest first, ✓ on the one you are on, the one
    before it chosen. ↑↓ or j/k select, ↵ or a digit goes, esc or q closes."""
    import select
    import termios
    import tty

    with History() as h:
        entries, cursor = list(h.entries), h.cursor
    names = tab_names()
    rows = listing(entries, cursor, set(names))
    colours = palette()
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    chosen_entry = None
    try:
        tty.setraw(fd)
        choice = first_choice(rows, cursor)
        while True:
            width, height = os.get_terminal_size(fd)
            sys.stdout.write(frame(rows, names, cursor, choice, width, height, colours))
            sys.stdout.flush()
            data = os.read(fd, 64)
            if data == b"\x1b" and select.select([fd], [], [], 0.025)[0]:
                data += os.read(fd, 64)  # an arrow's tail, not Esc on its own
            what, choice = keypress(choice, key_name(data), len(rows)) if rows else ("close", None)
            if what == "go":
                chosen_entry = rows[choice][0]
                break
            if what == "close":
                break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write("\x1b[0m\x1b[?7h\x1b[?25h")
        sys.stdout.flush()
    if chosen_entry is not None:
        goto(chosen_entry)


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
