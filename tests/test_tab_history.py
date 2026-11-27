"""tab_history.py: back and forward through herdr tabs, as a browser keeps them.

Every test but the socket ones runs on a fake herdr: the module's `rpc` is replaced and
HERDR_SOCKET_PATH points into the tmpdir, so nothing here can reach a real herdr and
move a real screen. Run with `python3 -m pytest`."""
import ast
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def load():
    spec = importlib.util.spec_from_file_location("tab_history", ROOT / "tab_history.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeHerdr:
    """Tabs, the focused one, and herdr's answers to the three calls the plugin makes.
    Any focus fires the plugin's tab.focused hook, as herdr does; with `hold` set the
    hooks wait in `held` instead, which is how a hook that finishes late is played."""

    def __init__(self, mod, names):
        self.mod = mod
        self.tabs = [f"w1:{n}" for n in names]
        self.focused = self.tabs[0]
        self.up = True
        self.hold = False
        self.held = []
        self.opened = []

    def rpc(self, method, params, timeout=2.0):
        if not self.up:
            return None
        if method == "workspace.list":
            ws = sorted({t.split(":")[0] for t in self.tabs} | {"w1"})
            return {"id": "x", "result": {"type": "workspace_list", "workspaces": [
                {"workspace_id": w, "label": {"w1": "main", "w2": "ebb"}.get(w, w),
                 "focused": w == self.focused.split(":")[0],
                 "active_tab_id": self.focused if w == self.focused.split(":")[0] else None}
                for w in ws]}}
        if method == "tab.list":
            return {"id": "x", "result": {"type": "tab_list", "tabs": [
                {"tab_id": t, "label": t.split(":")[1], "workspace_id": t.split(":")[0]}
                for t in self.tabs]}}
        if method == "plugin.pane.open":
            self.opened.append(params)
            return {"id": "x", "result": {"type": "ok"}}
        if method == "tab.focus":
            tab = params["tab_id"]
            if tab not in self.tabs:
                return {"id": "x", "error": {"code": "tab_not_found",
                                             "message": f"tab {tab} not found"}}
            self.go(tab)
            return {"id": "x", "result": {"type": "tab_info"}}
        raise AssertionError(f"the plugin asked herdr for {method}")

    def go(self, name):
        """Any move onto a tab: a key, a sidebar click, a CLI focus, a step of ours."""
        self.focused = name if ":" in name else f"w1:{name}"
        if self.hold:
            self.held.append(self.focused)
        else:
            self.mod.record(self.focused)

    def close(self, name, heard=True):
        self.tabs.remove(f"w1:{name}")
        if heard:
            self.mod.forget(f"w1:{name}")


@pytest.fixture
def mod(monkeypatch, tmp_path):
    monkeypatch.setenv("HERDR_PLUGIN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("HERDR_SOCKET_PATH", str(tmp_path / "no-herdr.sock"))
    monkeypatch.delenv("HERDR_PLUGIN_EVENT_JSON", raising=False)
    return load()


@pytest.fixture
def herdr(mod, monkeypatch):
    fake = FakeHerdr(mod, ["alpha", "beta", "gamma", "delta", "epsilon"])
    monkeypatch.setattr(mod, "rpc", fake.rpc)
    mod.record(fake.focused)
    return fake


def shown(mod):
    """The list as a line, the cursor's entry in brackets: `alpha [beta] gamma`."""
    with mod.History() as h:
        return " ".join(f"[{t[3:]}]" if i == h.cursor else t[3:]
                        for i, t in enumerate(h.entries))


def walk(herdr, *names):
    for n in names:
        herdr.go(n)


# ── the browser's contract ──────────────────────────────────────────────────
def test_back_and_forward_walk_the_list_as_a_browser_does(mod, herdr):
    walk(herdr, "beta", "gamma", "delta")
    assert shown(mod) == "alpha beta gamma [delta]"

    assert mod.step(-1) == "w1:gamma" and herdr.focused == "w1:gamma"
    assert shown(mod) == "alpha beta [gamma] delta", "a step lands without writing itself down"
    mod.step(-1)
    mod.step(-1)
    assert herdr.focused == "w1:alpha" and shown(mod) == "[alpha] beta gamma delta"
    assert mod.step(-1) is None and herdr.focused == "w1:alpha", "the start goes nowhere"

    assert mod.step(1) == "w1:beta" and shown(mod) == "alpha [beta] gamma delta"
    herdr.go("epsilon")
    assert shown(mod) == "alpha beta [epsilon]", "a move from the middle drops what lay ahead"
    assert mod.step(1) is None and herdr.focused == "w1:epsilon", "and the end goes nowhere"


def test_a_focus_onto_the_tab_you_are_on_writes_nothing(mod, herdr):
    walk(herdr, "beta", "beta")
    assert shown(mod) == "alpha [beta]"


def test_hooks_that_finish_out_of_order_write_down_where_herdr_is(mod, herdr):
    """Two quick moves, and gamma's hook runs before beta's. Trusting each event's tab
    would end the list on beta while the screen shows gamma; reading the focus at the
    hook makes beta a tab passed through."""
    herdr.hold = True
    walk(herdr, "beta", "gamma")
    for tab in reversed(herdr.held):
        mod.record(tab)
    assert shown(mod) == "alpha [gamma]"


def test_a_late_hook_from_two_quick_steps_back_keeps_the_way_forward(mod, herdr):
    walk(herdr, "beta", "gamma", "delta")
    herdr.hold = True
    mod.step(-1)
    mod.step(-1)
    for tab in herdr.held:                              # gamma's hook lands after the second step
        mod.record(tab)
    assert herdr.focused == "w1:beta"
    assert shown(mod) == "alpha [beta] gamma delta"


def test_with_herdr_unreadable_a_hook_writes_down_the_events_tab(mod, herdr, monkeypatch):
    monkeypatch.setattr(mod, "current_tab", lambda: None)
    mod.record("w1:gamma")
    assert shown(mod) == "alpha [gamma]"


# ── tabs that close ─────────────────────────────────────────────────────────
def test_a_closed_tab_leaves_the_list_and_its_neighbours_close_up(mod, herdr):
    walk(herdr, "beta", "gamma", "beta", "delta")
    herdr.close("gamma")
    assert shown(mod) == "alpha beta [delta]", "beta twice in a row is one step, not two"
    assert mod.step(-1) == "w1:beta"
    assert mod.step(-1) == "w1:alpha"


@pytest.mark.parametrize("close_hook_first", [True, False])
def test_closing_the_tab_you_are_on_lands_on_its_neighbour_either_way(mod, herdr, close_hook_first):
    """herdr fires tab.closed and then focuses a neighbour; the two hooks race."""
    walk(herdr, "beta", "gamma")
    mod.step(-1)                                        # on beta, gamma ahead
    herdr.tabs.remove("w1:beta")
    if close_hook_first:
        mod.forget("w1:beta")
        herdr.go("gamma")
    else:
        herdr.go("gamma")
        mod.forget("w1:beta")
    assert shown(mod) == "alpha [gamma]"
    assert mod.step(-1) == "w1:alpha"


def test_a_tab_gone_without_its_close_reaching_us_is_skipped_and_dropped(mod, herdr):
    walk(herdr, "beta", "gamma")
    herdr.close("beta", heard=False)
    assert mod.step(-1) == "w1:alpha" and herdr.focused == "w1:alpha"
    assert shown(mod) == "[alpha] gamma"
    assert mod.step(1) == "w1:gamma"


def test_forward_past_a_gone_tab_too(mod, herdr):
    walk(herdr, "beta", "gamma")
    mod.step(-1)
    mod.step(-1)                                        # on alpha
    herdr.close("beta", heard=False)
    assert mod.step(1) == "w1:gamma" and shown(mod) == "alpha [gamma]"


def test_herdr_out_of_reach_puts_the_cursor_back(mod, herdr):
    walk(herdr, "beta", "gamma")
    herdr.up = False
    assert mod.step(-1) is None
    herdr.up = True
    assert shown(mod) == "alpha beta [gamma]", "nothing dropped: herdr said nothing about beta"
    assert mod.step(-1) == "w1:beta"


# ── the file ────────────────────────────────────────────────────────────────
def test_the_list_keeps_the_last_hundred(mod, herdr):
    for i in range(150):
        herdr.tabs.append(f"w1:x{i}")
        herdr.go(f"x{i}")
    with mod.History() as h:
        assert len(h.entries) == mod.CAP == 100
        assert h.cursor == 99 and h.entries[-1] == "w1:x149" and h.entries[0] == "w1:x50"


def test_reset_starts_the_list_on_the_tab_herdr_is_on(mod, herdr):
    walk(herdr, "beta", "gamma")
    assert mod.main(["tab_history.py", "reset"]) == 0
    assert shown(mod) == "[gamma]", "so the first move after a restart has a way back"
    herdr.up = False
    assert mod.main(["tab_history.py", "reset"]) == 0
    assert shown(mod) == "", "herdr unreadable: empty, never a guess"


def test_a_broken_file_reads_as_empty(mod, herdr):
    (Path(os.environ["HERDR_PLUGIN_STATE_DIR"]) / "history.json").write_text("{not json")
    assert shown(mod) == ""
    herdr.go("gamma")
    assert shown(mod) == "[gamma]"


def test_a_cursor_past_the_end_is_brought_back_to_it(mod, herdr):
    (Path(os.environ["HERDR_PLUGIN_STATE_DIR"]) / "history.json").write_text(
        json.dumps({"entries": ["w1:alpha", "w1:beta"], "cursor": 7}))
    assert shown(mod) == "alpha [beta]"


def test_the_state_lives_in_herdrs_plugin_state_dir_by_default(mod, monkeypatch):
    monkeypatch.delenv("HERDR_PLUGIN_STATE_DIR")
    monkeypatch.setenv("XDG_STATE_HOME", "/somewhere")
    assert mod.state_dir() == "/somewhere/herdr/plugins/joannou.tab-history"


# ── the list ────────────────────────────────────────────────────────────────
def rows(mod, herdr):
    with mod.History() as h:
        entries, cursor = list(h.entries), h.cursor
    return [(i, t[3:]) for i, t in mod.listing(entries, cursor, set(herdr.tabs))], cursor


def test_the_list_names_each_open_tab_once_newest_first(mod, herdr):
    walk(herdr, "beta", "gamma", "beta", "delta")
    listed, cursor = rows(mod, herdr)
    assert listed == [(4, "delta"), (3, "beta"), (2, "gamma"), (0, "alpha")]
    assert mod.first_choice(mod.listing(*_state(mod), set(herdr.tabs)), cursor) == 1, \
        "it opens on the tab before this one: Enter alone is one step back"


def _state(mod):
    with mod.History() as h:
        return list(h.entries), h.cursor


def test_after_stepping_back_the_list_reads_around_where_you_are(mod, herdr):
    walk(herdr, "beta", "alpha", "gamma")
    mod.step(-1)
    mod.step(-1)                                       # on beta; alpha and gamma ahead
    listed, cursor = rows(mod, herdr)
    assert listed == [(3, "gamma"), (2, "alpha"), (1, "beta")], \
        "alpha stands at its latest place; beta, where you are, at the cursor"
    assert cursor == 1
    entries, cur = _state(mod)
    assert mod.first_choice(mod.listing(entries, cur, set(herdr.tabs)), cur) == 1, \
        "at the start of the history it opens on the next one forward"


def test_a_closed_tab_is_not_listed(mod, herdr):
    walk(herdr, "beta", "gamma")
    herdr.close("beta", heard=False)
    assert rows(mod, herdr)[0] == [(2, "gamma"), (0, "alpha")]


def test_a_pick_moves_the_cursor_and_keeps_the_way_forward(mod, herdr):
    walk(herdr, "beta", "gamma", "delta")
    assert mod.goto(1) == "w1:beta" and herdr.focused == "w1:beta"
    assert shown(mod) == "alpha [beta] gamma delta", "as a browser's history menu does"
    assert mod.step(1) == "w1:gamma"
    herdr.close("alpha", heard=False)
    assert mod.goto(0) is None and herdr.focused == "w1:gamma", "a tab gone since the list drew"
    assert shown(mod) == "beta [gamma] delta"


def test_keys_in_the_list():
    mod = load()
    k = mod.keypress
    assert k(0, "KEY_DOWN", 3) == ("move", 1) and k(2, "j", 3) == ("move", 2)
    assert k(1, "KEY_UP", 3) == ("move", 0) and k(0, "k", 3) == ("move", 0)
    assert k(0, "G", 3) == ("move", 2) and k(2, "g", 3) == ("move", 0)
    assert k(1, "\n", 3) == ("go", 1) and k(1, "KEY_ENTER", 3) == ("go", 1)
    assert k(1, "3", 3) == ("go", 2) and k(1, "4", 3) == ("move", 1), "a digit past the list"
    assert k(1, "\x1b", 3) == ("close", None) and k(1, "q", 3) == ("close", None)
    assert k(1, "x", 3) == ("move", 1)


def test_the_list_key_opens_the_popup_sized_to_it(mod, herdr):
    walk(herdr, "beta", "gamma")
    assert mod.main(["tab_history.py", "list"]) == 0
    [opened] = herdr.opened
    assert (opened["plugin_id"], opened["entrypoint"], opened["placement"]) == \
        (mod.PLUGIN_ID, mod.LIST_PANE, "popup")
    assert opened["height"] == 3 + 4, "three rows, a blank, the hint, the border"
    assert opened["width"] == len(mod.HINT) + 3 + 3, \
        "short names: the hint with room either side, the frame and herdr's own last column"
    for i in range(30):
        herdr.tabs.append(f"w1:a-rather-long-tab-name-{i:02}")
        herdr.go(f"a-rather-long-tab-name-{i:02}")
    mod.main(["tab_history.py", "list"])
    row = len(" 1 ▸ a-rather-long-tab-name-29 ✓ ")
    assert herdr.opened[-1] == {**herdr.opened[-1], "height": 30, "width": 1 + row + 3}


def test_the_whole_hint_fits_whatever_the_names(mod):
    """The pane is the popup's width less the frame and herdr's own last column: the hint
    fits with room either side at every size."""
    for names in ({}, {"w1:a": "a"}, {"w1:x": "x" * 40}):
        rows = [(i, t) for i, t in enumerate(names)]
        assert mod.popup_size(rows, names)["width"] - 3 >= len(mod.HINT) + 3
    assert mod.HINT == "↑↓ select  ↵ go  ⎋ close", \
        "herdr's words, one space after each glyph, two between the hints"


# ── herdr's look ────────────────────────────────────────────────────────────
GRUVBOX_HIS = {"theme": {"name": "gruvbox", "auto_switch": False, "custom": {
    "overlay0": "#bdae93", "active_row_bg": "#504945"}}}


def test_the_palette_is_herdrs_for_the_theme_its_config_names(mod):
    p = mod.palette(GRUVBOX_HIS)
    assert p == {"accent": "#d79921", "panel_bg": "#282828", "surface_dim": "#282828",
                 "overlay1": "#a89984", "text": "#ebdbb2"}, "gruvbox; his overrides touch none of these"
    assert mod.palette({"theme": {"name": "Gruvbox Dark"}})["accent"] == "#d79921", "herdr's aliases"
    assert mod.palette({})["panel_bg"] == "#181825", "no theme named: herdr's default, catppuccin"
    assert mod.palette({"theme": {"name": "no-such"}})["panel_bg"] == "#181825"
    assert set(mod.palette({"theme": {"name": "terminal"}}).values()) == {None}, \
        "the terminal theme is the terminal's own colours"
    assert mod.palette({"theme": {"auto_switch": True, "dark_name": "nord"}})["accent"] == "#88c0d0"


def test_the_configs_custom_colours_win(mod):
    p = mod.palette({"theme": {"name": "gruvbox", "custom": {
        "accent": "#ABC", "panel_bg": "#101010", "text": "not a colour", "mauve": "#ffffff"}}})
    assert (p["accent"], p["panel_bg"], p["text"]) == ("#aabbcc", "#101010", "#ebdbb2")


def test_the_config_is_read_from_where_herdr_keeps_it(mod, monkeypatch, tmp_path):
    (tmp_path / "herdr").mkdir()
    (tmp_path / "herdr" / "config.toml").write_text('[theme]\nname = "dracula"\n')
    monkeypatch.delenv("HERDR_CONFIG_PATH", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert mod.palette()["accent"] == "#bd93f9"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "nowhere"))
    assert mod.palette()["accent"] == "#89b4fa", "no config: herdr's default theme"


def test_rows_are_written_as_herdrs_settings_writes_them_with_a_number(mod):
    assert mod.row_text(0, "bake", chosen=True, here=False) == " 1 ▸ bake "
    assert mod.row_text(4, "i-often", chosen=False, here=True) == " 5   i-often ✓ "
    assert mod.row_text(9, "tenth", False, False) == "     tenth ", "no number past 9: no key for it"


def test_the_popup_paints_every_cell_in_herdrs_colours(mod):
    rows = [(2, "w1:c"), (1, "w1:b"), (0, "w1:a")]
    names = {"w1:a": "alpha", "w1:b": "beta", "w1:c": "gamma"}
    out = mod.frame(rows, names, cursor=2, choice=1, width=30, height=7,
                    colours=mod.palette(GRUVBOX_HIS))
    text, faint = "\x1b[0;38;2;235;219;178;48;2;40;40;40m", "\x1b[0;38;2;168;153;132;48;2;40;40;40m"
    chosen = "\x1b[0;1;38;2;40;40;40;48;2;215;153;33m"
    assert "\x1b[2;1H" + text + " " + chosen + " 2 ▸ beta".ljust(29) in out, \
        "the chosen row: one panel-coloured column, then the accent bar to the pane's edge, " \
        "matching herdr's own last column on the other side"
    assert "\x1b[1;1H" + text + " " + faint + " 1" + text + "   gamma ✓".ljust(27) in out, \
        "the number in the hint's colour, ✓ on the tab you're on"
    assert out.count("✓") == 1 and "\x1b[3;1H" + text + " " + faint + " 3" + text + "   alpha" in out
    hint = mod.HINT
    left = (30 + 1 - len(hint)) // 2
    assert "\x1b[7;1H" + faint + (" " * left + hint).ljust(30) in out, \
        "the hint centred across the frame's inside, this pane and herdr's column after it"
    assert "\x1b[8;1H" not in out and out.startswith("\x1b[?25l\x1b[?7l") and out.endswith("\x1b[0m")


def test_the_terminal_theme_marks_the_choice_by_reversing_it(mod):
    out = mod.frame([(0, "w1:a")], {"w1:a": "a"}, 0, 0, 20, 5, mod.palette({"theme": {"name": "terminal"}}))
    assert "\x1b[0;1;7m 1 ▸ a ✓ " in out and "38;2" not in out and "48;2" not in out


def test_keys_from_the_terminal(mod):
    k = mod.key_name
    assert (k(b"\x1b[A"), k(b"\x1bOB"), k(b"\r"), k(b"\x1b"), k(b"q"), k(b"3")) == \
        ("KEY_UP", "KEY_DOWN", "\n", "\x1b", "q", "3")
    assert k(b"\x1b[5~") == "unknown", "a key we don't use is not Esc"


def test_a_tab_in_another_workspace_is_named_with_it(mod, herdr):
    herdr.tabs.append("w2:main")
    assert mod.tab_names()["w2:main"] == "ebb · main"
    assert mod.tab_names()["w1:beta"] == "beta", "the workspace you are in goes unsaid"


# ── the commands herdr runs ─────────────────────────────────────────────────
def event(monkeypatch, kind, tab):
    monkeypatch.setenv("HERDR_PLUGIN_EVENT_JSON", json.dumps(
        {"event": kind, "data": {"type": kind, "tab_id": tab, "workspace_id": "w1"}}))


def test_the_hooks_take_their_tab_from_herdrs_event(mod, herdr, monkeypatch):
    walk(herdr, "beta", "gamma")
    event(monkeypatch, "tab_closed", "w1:beta")
    assert mod.main(["tab_history.py", "forget"]) == 0
    assert shown(mod) == "alpha [gamma]"
    herdr.up = False                                    # the focus unreadable: the event's tab
    event(monkeypatch, "tab_focused", "w1:delta")
    assert mod.main(["tab_history.py", "record"]) == 0
    assert shown(mod) == "alpha gamma [delta]"


def test_a_hook_with_no_event_does_nothing(mod, herdr, monkeypatch):
    monkeypatch.setenv("HERDR_PLUGIN_EVENT_JSON", "not json")
    assert mod.main(["tab_history.py", "forget"]) == 0
    assert shown(mod) == "[alpha]"


def test_the_keys_step(mod, herdr):
    walk(herdr, "beta")
    assert mod.main(["tab_history.py", "back"]) == 0 and herdr.focused == "w1:alpha"
    assert mod.main(["tab_history.py", "forward"]) == 0 and herdr.focused == "w1:beta"


def test_show_names_each_tab_and_marks_where_you_are(mod, herdr, capsys):
    walk(herdr, "beta", "gamma")
    mod.step(-1)
    herdr.close("gamma", heard=False)
    assert mod.main(["tab_history.py", "show"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "  alpha", "▶ beta", "  w1:gamma (closed)"]


def test_an_unknown_verb_is_refused(mod, herdr, capsys):
    assert mod.main(["tab_history.py", "backk"]) == 2
    assert "usage" in capsys.readouterr().err
    assert mod.main(["tab_history.py", "--help"]) == 0


def test_the_manifest_runs_each_verb_on_its_event_and_key(mod):
    m = tomllib.loads((ROOT / "herdr-plugin.toml").read_text())
    assert m["id"] == mod.PLUGIN_ID
    assert {a["id"]: a["command"][-1] for a in m["actions"]} == \
        {"back": "back", "forward": "forward", "list": "list"}
    assert {e["on"]: e["command"][-1] for e in m["events"]} == \
        {"tab.focused": "record", "tab.closed": "forget"}
    assert [s["command"][-1] for s in m["startup"]] == ["reset"]
    [pane] = m["panes"]
    assert (pane["id"], pane["placement"], pane["command"][-1]) == \
        (mod.LIST_PANE, "popup", "picker"), "the list key opens this pane by its id"
    for k in ("actions", "events", "startup", "panes"):
        for x in m[k]:
            assert x["command"][:3] == ["python3", "-I", "tab_history.py"], x
            assert mod.main(["tab_history.py", "--help"]) == 0
    assert shutil.which("python3"), "herdr runs these with python3 from its PATH"


def test_the_plugin_is_standard_library_only():
    """herdr starts it on every tab change, with -I: nothing outside the stdlib is there."""
    tree = ast.parse((ROOT / "tab_history.py").read_text())
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)
                for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree)
                 if isinstance(n, ast.ImportFrom) and n.module}
    assert imported and imported <= set(sys.stdlib_module_names), imported


def test_run_as_herdr_runs_it_with_no_herdr_to_reach(tmp_path):
    """The real script, its real socket code, a socket path that leads nowhere."""
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path),
           "HERDR_SOCKET_PATH": str(tmp_path / "gone.sock"),
           "HERDR_PLUGIN_STATE_DIR": str(tmp_path / "state")}
    run = lambda *a: subprocess.run([sys.executable, "-I", str(ROOT / "tab_history.py"), *a],
                                    env=env, capture_output=True, text=True, timeout=20)
    assert run("back").returncode == 0
    r = run("show")
    assert r.returncode == 0 and r.stdout == "no tab history yet\n"


# ── the socket itself ───────────────────────────────────────────────────────
@pytest.fixture
def herdr_socket(monkeypatch, mod):
    """A one-shot herdr on a real UNIX socket: it reads one request line and sends
    whatever `reply(request)` returns, a line each. Under /tmp, because macOS caps a
    socket path at 104 bytes and pytest's tmp_path can run longer."""
    d = tempfile.mkdtemp(prefix="th", dir="/tmp")
    path = os.path.join(d, "h.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)
    monkeypatch.setenv("HERDR_SOCKET_PATH", path)
    seen = {}

    def serve(reply):
        def run():
            conn, _ = srv.accept()
            with conn:
                buf = b""
                while b"\n" not in buf:
                    buf += conn.recv(65536)
                seen["request"] = json.loads(buf.split(b"\n")[0])
                for line in reply(seen["request"]):
                    conn.sendall((json.dumps(line) + "\n").encode())
        threading.Thread(target=run, daemon=True).start()
        return seen

    yield serve
    srv.close()
    shutil.rmtree(d, ignore_errors=True)


def test_one_line_each_way_and_the_reply_is_matched_by_id(mod, herdr_socket):
    seen = herdr_socket(lambda req: [
        {"event": "tab_focused", "data": {}},             # not ours: read past it
        {"id": req["id"], "result": {"type": "workspace_list", "workspaces": [
            {"workspace_id": "w2", "focused": False, "active_tab_id": "w2:t1"},
            {"workspace_id": "w1", "focused": True, "active_tab_id": "w1:t1DX"}]}}])
    assert mod.current_tab() == "w1:t1DX"
    assert seen["request"]["method"] == "workspace.list"


def test_a_refusal_comes_back_whole(mod, herdr_socket):
    herdr_socket(lambda req: [{"id": req["id"], "error": {
        "code": "tab_not_found", "message": "tab w1:t99 not found"}}])
    assert mod.rpc("tab.focus", {"tab_id": "w1:t99"})["error"]["code"] == "tab_not_found"


def test_a_server_that_hangs_up_is_none(mod, herdr_socket):
    herdr_socket(lambda req: [])
    assert mod.rpc("tab.list", {}) is None
