# herdr-tab-history

Back and forward through the [herdr](https://herdr.dev) tabs you have been on, like a browser.

Agents pull you around: you jump to the one that needs you (a notification with `prefix+o`,
a sidebar click, a script or tool that focuses its tab), answer it, and want to be back where
you were. Press back. Press it again for the tab before that.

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

Then bind two keys in `~/.config/herdr/config.toml` and run `herdr server reload-config`:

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
```

It needs `python3` (3.8 or later, standard library only) on the PATH herdr's server
starts with, on macOS or Linux.

**Pick keys herdr doesn't already use in prefix mode.** A built-in action on the same
key wins, and the command never runs, even though `herdr config check` says ok.
`prefix+o` and `prefix+minus` are taken by default. `prefix+left` and `prefix+right` are
free.

### The browser's keys, in Ghostty on macOS

Browsers go back and forward with ⌘[ and ⌘]. Ghostty can type your prefix keys for you.
Add these to its config and reload it with ⌘⇧,:

```
keybind = super+[=text:\x02\x1b[D
keybind = super+]=text:\x02\x1b[C
```

`\x02` is herdr's default prefix, Ctrl-B; use `\x13` if your prefix is Ctrl-S.
`\x1b[D` and `\x1b[C` are ← and →. These take ⌘[ and ⌘] from Ghostty's split
switching. Leave ⌘← and ⌘→ alone, because Ghostty uses them for the start and end of
the line.

## Two limits, both herdr's (0.9.3 to 0.9.5)

- **Every attached client shares one list.** herdr's focus events don't say which client
  moved, so a move on your phone goes into the same list as one at your desk.
- **A step moves every attached client.** A focus from a plugin goes over herdr's socket,
  and herdr moves all clients to it.

If you attach one client at a time, neither limit matters. `last_pane` has neither:
herdr's client keeps it per client.

## Speed

A step takes 25 to 50 ms on an Apple Silicon Mac, against about 5 ms for herdr's own
keys. Most of it is herdr starting the command. Apple's `/usr/bin/python3` adds about
40 ms of start-up, so if it's the `python3` herdr finds, put a faster Python earlier on
that PATH.

## How it works

herdr runs `tab_history.py` from the hooks in `herdr-plugin.toml`:

| Command | When | What it does |
|---|---|---|
| `record` | on every `tab.focused` | writes down the tab herdr has in focus now |
| `forget` | on every `tab.closed` | drops that tab from the list |
| `back`, `forward` | from your keys | move one step along the list |
| `reset` | when herdr's server starts | starts a new list on the tab herdr opens on |

- **`record` reads the focus instead of trusting the event's tab.** Hooks are separate
  processes and can finish out of order.
- **A step moves the cursor before it focuses the tab.** The `tab.focused` that follows
  then finds the cursor already there, so the step isn't written down twice.
- **A tab that closed without its event arriving** is skipped on the next step and
  dropped.
- **If herdr doesn't answer,** the cursor goes back where it was.

The list is `history.json` in herdr's state directory for the plugin
(`~/.local/state/herdr/plugins/joannou.tab-history/` by default).
`python3 tab_history.py show`, run in the plugin's directory (`herdr plugin list` shows
where), prints it with your current place marked.

## Tested

The plugin was tested end to end on herdr 0.9.3 on macOS, driving a real client in an
isolated session. The hooks, plugin API and focus handling it relies on are unchanged in
0.9.5's source. The tests run with `python3 -m pytest`, on macOS and Linux in CI.

## Uninstall

```sh
herdr plugin uninstall joannou.tab-history
```

Then remove the two `[[keys.command]]` blocks from your config.

## License

MIT
