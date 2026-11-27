# herdr-tab-history

Back and forward through the [herdr](https://herdr.dev) tabs you have been on, like a browser,
and a list of them to pick from.

Agents pull you around: you jump to the one that needs you (a notification with `prefix+o`,
a sidebar click, a script or tool that focuses its tab), answer it, and want to be back where
you were. Press back. Press it again for the tab before that. Or open the list and pick.

herdr's own `last_pane` key flips between this tab and the last one. This plugin keeps
the whole trail: step back as far as you like, then forward again. Moving somewhere new
after stepping back drops what lay ahead, as a browser does.

It records every tab herdr reports focused: your keys, a sidebar click, a focus sent by
the CLI or another tool, a neighbour taking over when a tab closes. Closed tabs drop out
of the list, and the last 100 moves are kept.

## Install

```sh
herdr plugin install joannou/herdr-tab-history
```

Then bind three keys in `~/.config/herdr/config.toml` and run `herdr server reload-config`:

```toml
[[keys.command]]
key = "prefix+left"
type = "plugin_action"
command = "joannou.tab-history.back"
description = "back to the previous tab"

[[keys.command]]
key = "prefix+right"
type = "plugin_action"
command = "joannou.tab-history.forward"
description = "forward to the next tab"

[[keys.command]]
key = "prefix+down"
type = "plugin_action"
command = "joannou.tab-history.list"
description = "list the tab history"
```

It needs `python3` (3.8 or later, standard library only) on the PATH herdr's server
starts with, on macOS or Linux.

**Pick keys herdr doesn't already use in prefix mode.** A built-in action on the same
key wins, and the command never runs, even though `herdr config check` says ok.
`prefix+o` and `prefix+minus` are taken by default. `prefix+left`, `prefix+right` and
`prefix+down` are free.

### The browser's keys, in Ghostty on macOS

Browsers go back and forward with ⌘[ and ⌘], and open their history with ⌘Y. Ghostty can
type your prefix keys for you. Add these to its config and reload it with ⌘⇧,:

```
keybind = super+[=text:\x02\x1b[D
keybind = super+]=text:\x02\x1b[C
keybind = super+y=text:\x02\x1b[B
keybind = super+k=text:\x02g/
```

`\x02` is herdr's default prefix, Ctrl-B; use `\x13` if your prefix is Ctrl-S.
`\x1b[D`, `\x1b[C` and `\x1b[B` are ←, → and ↓. ⌘[ and ⌘] are taken from Ghostty's split
switching. Leave ⌘← and ⌘→ alone, because Ghostty uses them for the start and end of
the line.

The last line isn't this plugin. It makes ⌘K open herdr's own Go to with its search ready,
as Slack's ⌘K does, and takes ⌘K from Ghostty's clear screen.

## Keys

| | In herdr, in any terminal (a phone too) | With Ghostty on a Mac ([above](#the-browsers-keys-in-ghostty-on-macos)) |
|---|---|---|
| Back through your tab history | prefix ← | ⌘[ |
| Forward again | prefix → | ⌘] |
| The history list | prefix ↓ | ⌘Y |
| Search every tab (herdr's own Go to) | prefix g, then / | ⌘K |
| Jump to the last tab and back (herdr's own `last_pane`) | prefix Tab | |

- **prefix** is herdr's prefix key, Ctrl-B unless you changed it. Let go of it before the
  next key.
- **The jump to the last tab** is herdr's own `last_pane`, which herdr leaves unbound: add
  `last_pane = ["prefix+tab"]` under `[keys]`, which takes the key from herdr's
  `cycle_pane_next`. It moves only the screen you press it on;
  the history keys move every attached screen (see the two limits below).
- **In the list:** ↑ ↓ or `j` `k` select, ↵ goes, `1` to `9` jump to that row, ⎋ or `q`
  closes.

## The list

The list key opens a popup of your history, newest first, with each tab once and a ✓ on
the one you're on. It opens on the tab before this one, so the list key then Enter is one
step back.

<img src="docs/list.png" width="405" alt="The history list: ✓ on the tab you're on, ▸ on the one before it, a number on each row">

- **Select:** ↑ ↓ or `j` `k`.
- **Go:** Enter goes to the selected tab; the number on a row (1 to 9) goes straight to it.
- **Close:** Esc or `q`.

Picking moves your place in the history, as a browser's history menu does, so the way
forward stays.

**It looks like herdr's own lists.** It's drawn the way herdr's settings draws its rows:
the selected one in your theme's accent colour, marked ▸, on herdr's panel colour. The
colours come from the theme your herdr config names, with its `[theme.custom]` overrides.
The plugin carries a copy of herdr 0.9.3's built-in theme colours, so a theme herdr
changes later may be a shade off until the plugin catches up.

## Two limits, both herdr's (0.9.3 to 0.9.5)

- **Every attached client shares one list.** herdr's focus events don't say which client
  moved, so a move on your phone goes into the same list as one at your desk.
- **A step moves every attached client.** A focus from a plugin goes over herdr's socket,
  and herdr moves all clients to it.

If you attach one client at a time, neither limit matters. `last_pane` has neither:
herdr's client keeps it per client.

## Speed

On an Apple Silicon Mac:

- **A step** takes 25 to 50 ms, against about 5 ms for herdr's own keys.
- **The list** opens in about 70 ms.
- **A pick** from the list lands in about 30 ms.

Most of each is herdr starting the command. Apple's `/usr/bin/python3` adds about 40 ms of
start-up. If that's the `python3` herdr finds, put a faster Python earlier on that PATH.

## How it works

herdr runs `tab_history.py` from the hooks in `herdr-plugin.toml`:

| Command | When | What it does |
|---|---|---|
| `record` | on every `tab.focused` | writes down the tab herdr has in focus now |
| `forget` | on every `tab.closed` | drops that tab from the list |
| `back`, `forward` | from your keys | move one step along the list |
| `list` | from your key | opens the `list` popup, sized to fit |
| `picker` | inside the popup | draws the list and goes where you pick |
| `reset` | when herdr's server starts | starts a new list on the tab herdr opens on |

- **`record` reads the focus instead of trusting the event's tab.** Hooks are separate
  processes and can finish out of order.
- **A step or a pick moves the cursor before it focuses the tab.** The `tab.focused` that
  follows then finds the cursor already there, so the move isn't written down twice.
- **A tab that closed without its event arriving** is skipped on the next step and
  dropped.
- **If herdr doesn't answer,** the cursor goes back where it was.

The list is `history.json` in herdr's state directory for the plugin
(`~/.local/state/herdr/plugins/joannou.tab-history/` by default).
`python3 tab_history.py show`, run in the plugin's directory (`herdr plugin list` shows
where), prints it with your current place marked.

## Tested

The plugin was tested end to end on herdr 0.9.3 on macOS, driving a real client in an
isolated session. That covers back, forward, the list (including on a 50-column screen),
and picking by Enter, arrows and digits. The hooks, plugin API and focus handling it relies
on are unchanged in 0.9.5's source. The tests run with `python3 -m pytest`, on macOS and
Linux in CI.

## Uninstall

```sh
herdr plugin uninstall joannou.tab-history
```

Then remove the three `[[keys.command]]` blocks from your config.

## License

MIT
