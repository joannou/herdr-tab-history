#!/usr/bin/env python3
"""Back and forward through the herdr tabs you have been on, as a browser keeps them.

A herdr plugin: herdr-plugin.toml beside this names what herdr runs, and when.
  record    on every tab.focused: your keys, a sidebar click, a focus from the CLI, a close
  forget    on every tab.closed
  back      from a key bound to joannou.tab-history.back
  forward   from a key bound to joannou.tab-history.forward
  reset     at server start, so the list never names a tab from before a restart;
            it starts on the tab herdr opens on
  show      the list, for a person: python3 tab_history.py show

The list and its cursor work as a browser's: back and forward move the cursor, and a
move made from the middle drops what lay ahead of it. Two things are herdr's, not this
plugin's: its focus events do not say which client moved, so every attached client
shares one list; and a step focuses over herdr's socket, which moves every attached
client. herdr's own `last_pane` key is the one-step toggle without either limit.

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


def step(d):
    """Back (-1) or forward (+1): the tab it focused, or None at the end of the list.
    The cursor moves BEFORE the focus, so the tab.focused that follows finds it already
    there. A tab gone without its tab.closed reaching us is dropped and the step goes on
    past it; herdr out of reach puts the cursor back where it was."""
    while True:
        with History() as h:
            i = h.cursor + d
            if not 0 <= i < len(h.entries):
                return None
            came_from, target = h.cursor, h.entries[i]
            h.cursor = i
        reply = rpc("tab.focus", {"tab_id": target})
        if reply and "error" not in reply:
            return target
        gone = bool(reply) and (reply.get("error") or {}).get("code") == "tab_not_found"
        with History() as h:
            ours = h.cursor == i and i < len(h.entries) and h.entries[i] == target
            if ours and gone:
                h.entries, h.cursor = squeezed(h.entries, came_from, drop=target)
            elif ours:
                h.cursor = came_from
        if not (ours and gone):
            return None


def show():
    reply = rpc("tab.list", {}) or {}
    labels = {t["tab_id"]: t.get("label") or t["tab_id"]
              for t in (reply.get("result") or {}).get("tabs") or []}
    with History() as h:
        entries, cursor = list(h.entries), h.cursor
    if not entries:
        print("no tab history yet")
        return
    for i, tab in enumerate(entries):
        name = labels.get(tab, f"{tab} (closed)") if labels else tab
        print(f"{'▶' if i == cursor else ' '} {name}")


def event_tab():
    """The tab an event hook was run for, from the event herdr hands it."""
    try:
        event = json.loads(os.environ.get("HERDR_PLUGIN_EVENT_JSON") or "{}")
    except ValueError:
        return None
    return ((event.get("data") or {}) if isinstance(event, dict) else {}).get("tab_id")


USAGE = "usage: tab_history.py back | forward | show | record | forget | reset"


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
