# weechat

Short reference for this setup. Anything not listed is a WeeChat default:
`/key list` shows every key, `/help <command>` explains a command.

## Install

Arch, from the repos and the AUR:

    pacman -S weechat aspell-en
    paru -S weechat-matrix weechat-vimode-git weechat-edit-git weechat-notify-send

`weechat-matrix` pulls in python-matrix-nio, python-olm, python-pycryptodome
and the rest. Then copy `.config/weechat/` (without `sec.conf`), link
`/usr/share/weechat/python/{vimode,edit,notify_send}.py` into
`python/autoload/`, and set the matrix server and `/secure set mxpass`.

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
- `/buffer <room name>` jumps to a room (`human_buffer_names` is on).
- PgUp fetches older messages, 50 at a time, until the start of the room.
- `/olm info all <user-id>`: the devices of a user.
- A device cross-signed by its owner is trusted, no `⚠` on its messages.
  Identities are pinned on first sight; `/identity <user-id>` shows one,
  `/identity accept <user-id>` takes a changed one after checking with them.
- `/olm verify <user-id> *`: trust the devices of a user without the emoji
  check, for ones never cross-signed. `/olm blacklist <user-id> <device>` to never share keys with one.
- `/olm import <file> <passphrase>`: room keys exported from another client.
  Lines already shown as undecryptable are decrypted again.

`/olm` and `/crosssign` only work in a matrix buffer: the server buffer
(independent, not merged with core) or a room.

### Verifying this device

Emoji verification is useless here: Sable and Voyage cancel the plugin's
legacy SAS flow, Element and Nheko no longer offer password login. Cross-sign
with the recovery key or the secret storage passphrase instead, through the
secure store so it never shows on screen (typed directly, it is masked and
kept out of the history):

    /secure set ssss <recovery key or passphrase>
    /crosssign ${sec.data.ssss}
    /secure del ssss

Sable and Voyage then show the device as verified.

## Config

- `matrix.conf` is tracked. The password lives in the secure store as `mxpass`
  and the file only refers to it, with `${sec.data.mxpass}`. Weechat asks for
  the passphrase of the store at startup.
- `python/autoload/weechat-matrix.py` is a copy of
  https://codeberg.org/bachoseven/matrix-weechat, a wrapper that runs the
  installed, unmaintained plugin and patches it. Copy it, never symlink it:
  Weechat runs each Python script in its own interpreter, so the patches have
  to live in the same file as the plugin. The installed plugin is read at
  every start, so a package update needs no change here.
- The wrapper fixes messages from other clients being dropped, history on
  tuwunel, Element key imports, and saves `matrix.conf` on quit.
- `plugins.conf` is tracked too. `plugins.var.python.matrix.trust_unverified`
  is off there: cross-signed devices get room keys anyway. A message to a
  room with a device nobody cross-signed is held back: resend it or run
  `/send-anyways`.
- Never `/python reload` it: nio does not survive a second interpreter and
  the plugin stays gone until a restart. Restart `mx` instead.
- `logger.file.auto_log` is off, no plaintext logs. Older ones in `logs/` are
  not deleted by that.
- The `mx` alias drops the `libenchant-WARNING` lines printed at startup. They
  come from the spell plugin looking for backends that are not installed.
