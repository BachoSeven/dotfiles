# weechat

Short reference for this setup. Anything not listed is a WeeChat default:
`/key list` shows every key, `/help <command>` explains a command.

## Modes

vimode is loaded, so the input line has vim modes.

- `Esc`: normal mode. `i`, `a`, `A`, `I`, `cc`: back to insert mode.
- `:` in normal mode runs a command. In insert mode, just type `/`.
- Normal mode edits: `h l w b e 0 ^ $` move, `x` deletes a char, `r<char>`
  replaces it, `~` flips its case, `dd` clears the line, `D` and `C` delete to
  its end, `yy` and `p` yank and put, `u` and `Ctrl-r` undo and redo.
- `J` and `K` scroll a line, `Ctrl-d` and `Ctrl-u` half a page, `gg` and `G` go
  to the top and the bottom.
- `/text` and `?text` search the buffer, `n` and `N` jump between matches.

## Buffers and windows

- `Alt-a`: jump to the buffer with the latest activity. `Alt-j N`: buffer N.
- `Alt-p` and `Alt-n`: previous and next highlight. `Alt-h`: clear the hotlist.
- `Alt-<` and `Alt->`: previous and next visited buffer. `Alt-x`: zoom.
- `Alt-u`: first unread line. `Alt-Home` and `Alt-End`: top and bottom.
- `Ctrl-w` then `h j k l`: move between windows. Then `s` or `v` to split, `x`
  to swap, `q` to merge.
- `Alt-l`: bare display, to select text with the mouse.

## Matrix

- `/matrix connect <server>`, `/matrix disconnect <server>`,
  `/matrix server list`.
- `/matrix help <topic>`: the topic is required.
- `Alt-k`, then `r` on a message: reply to it.
- `/edit` and `/fenced`: compose in `$EDITOR`, plain or inside code fences.
- `/olm info all <user-id>`: the devices of a user.
- `/olm verification start|accept|confirm|cancel <user-id> <device-id>`:
  interactive check with emoji.
- `/olm verify <user-id> *`: trust the devices of a user without the emoji
  check.

`/olm` prints into the server buffer, which is merged with the core one. Run
it there: from a room nothing seems to happen.

Start a verification from weechat. The plugin only handles the to-device kind,
and a request started from Sable never showed up here.

## Config

- `matrix.conf` is tracked. The password lives in the secure store as `mxpass`
  and the file only refers to it, with `${sec.data.mxpass}`. Weechat asks for
  the passphrase of the store at startup.
- `python/autoload/weechat-matrix.py` is a wrapper around the installed plugin,
  not a symlink to it. The plugin is unmaintained, so the wrapper carries two
  fixes: a foreign transaction id no longer stops the sync loop, and
  `matrix.conf` is saved when the script unloads. The installed file is read
  at every start, so a package update needs no change here.
- Weechat runs each Python script in its own interpreter, so the fixes cannot
  live in a separate script. A second script that imports `nio` also breaks
  the import of the plugin.
- The `mx` alias drops the `libenchant-WARNING` lines printed at startup. They
  come from the spell plugin looking for backends that are not installed.
