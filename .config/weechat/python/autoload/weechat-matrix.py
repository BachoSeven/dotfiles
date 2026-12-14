# weechat-matrix 0.3.0 (unmaintained since 2023) with two local fixes.
#
# WeeChat runs every Python script in its own interpreter, so the fixes have
# to be in the same file as the plugin: run the installed script here, then
# patch what it just defined. The installed file is read at every start, so a
# package update needs nothing here.
#
# 1. A transaction id that this client did not generate arrived on a timeline
#    event (seen with tuwunel). The plugin takes every transaction id for one
#    of its own UUIDs and raises "badly formed hexadecimal UUID string" in the
#    sync callback, which stops the sync loop. Foreign ids are cleared, so the
#    message is printed like any other.
# 2. weechat does not save matrix.conf on quit: the plugin frees it while the
#    script unloads, before the other files are written. Changes made with
#    /set or /matrix server add were lost. Save it at unload, while the plugin
#    still holds its options.

import weechat

PLUGIN = "/usr/share/weechat/python/weechat-matrix.py"

with open(PLUGIN) as _plugin_file:
    exec(compile(_plugin_file.read(), PLUGIN, "exec"), globals())

# The plugin keeps the server buffer merged into core unless this is set, and
# /olm only works in its own buffer. Set it before the buffer is created; the
# plugin then unmerges it itself.
weechat.config_option_set(
    weechat.config_get("matrix.look.server_buffer"), "independent", 1
)

from uuid import UUID

from matrix.buffer import RoomBuffer

_timeline_event = RoomBuffer.handle_timeline_event


def _fixed_timeline_event(self, event, extra_tags=None):
    if getattr(event, "transaction_id", None):
        try:
            UUID(event.transaction_id)
        except ValueError:
            event.transaction_id = None
    return _timeline_event(self, event, extra_tags)


RoomBuffer.handle_timeline_event = _fixed_timeline_event

# Element exports some Megolm sessions with empty sender_claimed_keys, which
# nio rejects with "'ed25519' is a required property". Fill it with an empty
# string: the Megolm session key is still usable for decryption.
import json
from nio.crypto import olm_machine as _olm_machine

_decrypt_and_read = _olm_machine.decrypt_and_read


def _tolerant_decrypt_and_read(infile, passphrase):
    sessions = json.loads(_decrypt_and_read(infile, passphrase))
    for session in sessions:
        if isinstance(session, dict) and session.get("sender_claimed_keys") == {}:
            session["sender_claimed_keys"] = {"ed25519": ""}
    return json.dumps(sessions).encode()


_olm_machine.decrypt_and_read = _tolerant_decrypt_and_read

_unload = matrix_unload_cb


def matrix_unload_cb():
    weechat.config_write(G.CONFIG._ptr)
    return _unload()
