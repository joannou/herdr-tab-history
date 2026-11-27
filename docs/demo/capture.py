"""Record the README's demo of the list: an isolated herdr (its own HOME, XDG dirs and
socket, never yours), five demo tabs visited in turn, this plugin linked, keys typed
through a pty. Writes
<out>/events.json, the screen's bytes and each key pressed, with their times; render.py turns
that into docs/demo.gif.

    python3 -I docs/demo/capture.py /tmp/th-demo . /tmp/th-demo-out 72 18
    python3 -m venv /tmp/th-venv && /tmp/th-venv/bin/pip install pyte pillow
    /tmp/th-venv/bin/python docs/demo/render.py /tmp/th-demo-out/events.json docs/list.png

The socket path is relative ("../run/h.sock") because macOS caps a socket path at 104
bytes and a deep sandbox directory runs past it."""
import base64, fcntl, json, os, pty, shutil, struct, subprocess, sys, termios, threading, time, tomllib

SB, SRC, OUT, COLS, ROWS = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
shutil.rmtree(SB, ignore_errors=True)
for d in ("home", "config/herdr", "run"):
    os.makedirs(f"{SB}/{d}", exist_ok=True)
os.makedirs(OUT, exist_ok=True)
PL = f"{SB}/plugin"
shutil.copytree(SRC, PL, ignore=shutil.ignore_patterns("__pycache__", ".git", "tests", ".github", "docs"))
PID = tomllib.load(open(f"{PL}/herdr-plugin.toml", "rb"))["id"]
cfg = '''onboarding = false
[keys]
[ui]
pane_scrollbars = false
sidebar_collapsed_mode = "compact"
[theme]
name = "gruvbox"
[update]
'''
for k, verb in (("left", "back"), ("right", "forward"), ("down", "list")):
    cfg += f'\n[[keys.command]]\nkey = "prefix+{k}"\ntype = "plugin_action"\ncommand = "{PID}.{verb}"\n'
open(f"{SB}/config/herdr/config.toml", "w").write(cfg)
RUN = f"{SB}/run"
os.chdir(RUN)
env = {"PATH": os.environ["PATH"], "HOME": f"{SB}/home", "TERM": "xterm-256color", "LANG": "en_US.UTF-8",
       "COLORTERM": "truecolor",
       "XDG_CONFIG_HOME": f"{SB}/config", "XDG_STATE_HOME": f"{SB}/state",
       "XDG_DATA_HOME": f"{SB}/data", "XDG_CACHE_HOME": f"{SB}/cache", "SHELL": "/bin/zsh",
       "HERDR_SOCKET_PATH": "../run/h.sock", "PS1": "%F{green}%1~%f $ "}
STATE = f"{SB}/state/herdr/plugins/{PID}/history.json"

master, slave = pty.openpty()
fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
def ctty():
    os.setsid(); fcntl.ioctl(0, termios.TIOCSCTTY, 0)
client = subprocess.Popen(["herdr"], stdin=slave, stdout=slave, stderr=slave, cwd=RUN, env=env,
                          preexec_fn=ctty, close_fds=True)
os.close(slave)
events, captions, lock = [], [], threading.Lock()
T0 = time.monotonic()
def reader():
    while True:
        try:
            d = os.read(master, 65536)
        except OSError:
            return
        if not d:
            return
        with lock:
            events.append([time.monotonic() - T0, base64.b64encode(d).decode()])
threading.Thread(target=reader, daemon=True).start()
def h(*a):
    r = subprocess.run(["herdr", *a], env=env, capture_output=True, text=True, timeout=10)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {}
for _ in range(150):
    if os.path.exists("h.sock") and "result" in h("tab", "list"):
        break
    time.sleep(0.1)
h("plugin", "link", PL)
SCENES = {
    "api": ("api", "uvicorn app:api --reload", ["INFO:     Uvicorn running on http://127.0.0.1:8000",
                                             "INFO:     Application startup complete.",
                                             "INFO:     GET /users 200 OK"]),
    "web": ("web", "npm run dev", ["  VITE v5.4.2  ready in 312 ms", "",
                                   "  ➜  Local:   http://localhost:5173/"]),
    "docs": ("docs", "vim README.md", ["# Getting started", "", "Install the CLI, then run `app init`."]),
    "tests": ("tests", "pytest -q", ["........................................ [100%]",
                                     "40 passed in 1.84s"]),
    "deploy": ("deploy", "claude", ["> ship the release branch", ""]),
}
def scene(name):
    d, cmd, lines = SCENES[name]
    body = "".join(f"{l}\\n" for l in lines)
    ask = ""
    if name == "deploy":                 # an agent waiting on you: answer it, and it's done
        ask = ("printf '\\033[33m●\\033[0m Release v2.4.0 is ready. Deploy to production? (y/n) '; "
               "read a; printf '\\n\\033[32m✓\\033[0m Deployed v2.4.0 to production\\n'; ")
    return f"clear; printf '\\033[32m~/{d}\\033[0m $ {cmd}\\n{body}'; {ask}stty -echo; sleep 100000\n"
first = h("tab", "list")["result"]["tabs"][0]["tab_id"]
h("tab", "rename", first, "api")
h("workspace", "rename", "w1", "my-app")
for n in ("web", "docs", "tests", "deploy"):
    h("tab", "create", "--label", n, "--no-focus")
tabs = {t["label"]: t for t in h("tab", "list")["result"]["tabs"]}
for n, t in tabs.items():
    pane = t.get("root_pane_id") or (h("tab", "get", t["tab_id"]).get("result", {}).get("tab", {}).get("root_pane_id"))
    if not pane:
        panes = h("pane", "list").get("result", {}).get("panes", [])
        pane = next(p["pane_id"] for p in panes if p.get("tab_id") == t["tab_id"])
    h("pane", "send-text", pane, scene(n))
time.sleep(2.0)
P = b"\x02"                              # herdr's default prefix, Ctrl-B
os.write(master, P + b"b"); time.sleep(0.5)   # fold herdr's sidebar: the list is the subject
# A history to list: api, web, tests, deploy, then docs, where the demo starts.
h("tab", "focus", tabs["api"]["tab_id"]); time.sleep(0.8)
subprocess.run(["python3", "-I", "tab_history.py", "reset"], cwd=PL,
               env=dict(env, HERDR_PLUGIN_STATE_DIR=os.path.dirname(STATE)), check=True)
for n in ("web", "tests", "deploy", "docs"):
    h("tab", "focus", tabs[n]["tab_id"]); time.sleep(0.6)
time.sleep(0.8)
START = time.monotonic() - T0           # the demo starts here; what came before draws the screen

def key(b, label, hold):
    """Type a key, and note it for the keycaps render.py shows on the screen as it lands."""
    captions.append([time.monotonic() - T0, label]); os.write(master, b); time.sleep(hold)
LIST, DOWN, UP, ENTER, ESC = P + b"\x1b[B", b"\x1b[B", b"\x1b[A", b"\r", b"\x1b"
# Every part of the list: it opens on the tab before (✓ marks where you are), so ↵ alone
# is a step back; ↑↓ choose; a row's number goes straight there; ⎋ closes, nothing moves.
time.sleep(1.0)
key(LIST, ["⌃B", "↓"], 1.6)
key(ENTER, ["↵"], 1.3)
key(LIST, ["⌃B", "↓"], 1.1)
key(DOWN, ["↓"], 0.55); key(DOWN, ["↓"], 0.6); key(UP, ["↑"], 0.7)
key(ENTER, ["↵"], 1.3)
key(LIST, ["⌃B", "↓"], 1.1)
key(b"1", ["1"], 1.3)
key(LIST, ["⌃B", "↓"], 1.1)
key(ESC, ["⎋"], 1.6)
END = time.monotonic() - T0
with lock:
    json.dump({"cols": COLS, "rows": ROWS, "start": START, "end": END, "events": events, "keys": captions},
              open(f"{OUT}/events.json", "w"))
print("events", len(events), "keys", len(captions), "seconds %.1f" % (END - START))
print("history:", open(STATE).read())
subprocess.run(["herdr", "server", "stop"], env=env, capture_output=True, timeout=15)
client.terminate()
