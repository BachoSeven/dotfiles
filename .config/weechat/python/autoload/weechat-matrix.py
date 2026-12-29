# matrix-weechat: fixes and extras for weechat-matrix 0.3.0
#
# Copyright (C) 2026 bachoseven
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. See LICENSE.
#
# weechat-matrix is unmaintained. WeeChat runs every Python script in its own
# interpreter, so fixes cannot live in a second script: this file runs the
# installed plugin in its own namespace, then patches what it defined. A
# package update of the plugin needs no change here.
#
# Install it in place of the plugin, as a regular file (not a symlink):
#   cp weechat-matrix.py ~/.local/share/weechat/python/autoload/
# and make sure the plugin itself is not autoloaded as well.

import os

import weechat


def _find_plugin():
    # No WeeChat API call works before the plugin registers the script, so
    # only look at the environment and the file system here.
    here = os.path.realpath(__file__) if "__file__" in globals() else ""
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser(
        "~/.local/share")
    candidates = [
        os.environ.get("WEECHAT_MATRIX_PLUGIN", ""),
        "/usr/share/weechat/python/weechat-matrix.py",
        "/usr/local/share/weechat/python/weechat-matrix.py",
        os.path.join(data, "weechat", "python", "matrix.py"),
        os.path.expanduser("~/.weechat/python/matrix.py"),
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.path.realpath(path) != here:
            return path
    raise ImportError(
        "weechat-matrix not found, set WEECHAT_MATRIX_PLUGIN to its main "
        "script (tried: {})".format(", ".join(p for p in candidates if p))
    )


PLUGIN = _find_plugin()

with open(PLUGIN) as _plugin_file:
    exec(compile(_plugin_file.read(), PLUGIN, "exec"), globals())

# Options of this wrapper live in plugins.var.python.matrix.*, read on use so
# /set takes effect at once.
_OPTIONS = {
    "trust_unverified": (
        "off",
        "on: always share room keys with unverified devices (blacklisted "
        "ones are still skipped), so messages are never held back; off: "
        "plugin default, resend the message or use /send-anyways",
    ),
    "backlog_limit": (
        "50",
        "number of events fetched per history request (PgUp), 1-500",
    ),
    "verbose_history": (
        "off",
        "on: explain in the room buffer why a history fetch did not start",
    ),
}

for _name, (_default, _desc) in _OPTIONS.items():
    if not weechat.config_is_set_plugin(_name):
        weechat.config_set_plugin(_name, _default)
    weechat.config_set_desc_plugin(_name, _desc)


def _opt_on(name):
    return bool(weechat.config_string_to_boolean(
        weechat.config_get_plugin(name)
    ))


def _opt_int(name, low, high):
    try:
        value = int(weechat.config_get_plugin(name))
    except ValueError:
        value = int(_OPTIONS[name][0])
    return max(low, min(high, value))


# /olm prints into the server buffer and only works there, which is useless
# while that buffer is merged with core. Unmerge it, unless the user chose a
# layout explicitly.
_server_buffer = weechat.config_get("matrix.look.server_buffer")
if (weechat.config_string(_server_buffer)
        == weechat.config_string_default(_server_buffer)):
    weechat.config_option_set(_server_buffer, "independent", 1)

# WeeChat frees matrix.conf while the script unloads, before config files are
# written on quit, so /set changes to matrix.* were lost. Save it at unload.
_unload = matrix_unload_cb


def matrix_unload_cb():
    weechat.config_write(G.CONFIG._ptr)
    return _unload()

# Transaction ids. The plugin takes every transaction id on a timeline event
# for one of its own UUIDs: a foreign or non-UUID id (seen with tuwunel)
# raised in the sync callback and stopped the sync loop, and messages sent
# from this account's other clients were silently dropped. Keep an id only if
# it matches a message this client sent.
from uuid import UUID

from matrix.buffer import RoomBuffer

_handle_timeline_event = RoomBuffer.handle_timeline_event


def _own_transaction(room_buffer, transaction_id):
    try:
        uuid = (transaction_id if isinstance(transaction_id, UUID)
                else UUID(str(transaction_id)))
    except (ValueError, TypeError):
        return False
    return (uuid in room_buffer.sent_messages_queue
            or uuid in room_buffer.printed_before_ack_queue)


def _patched_timeline_event(self, event, extra_tags=None):
    transaction_id = getattr(event, "transaction_id", None)
    if transaction_id and not _own_transaction(self, transaction_id):
        event.transaction_id = None
    return _handle_timeline_event(self, event, extra_tags)


RoomBuffer.handle_timeline_event = _patched_timeline_event

# Key import. Element exports some Megolm sessions with empty
# sender_claimed_keys, which nio rejects ("'ed25519' is a required
# property"). The session key is still good for decryption: fill the field.
import json

from nio.crypto import olm_machine as _olm_machine

_decrypt_and_read = _olm_machine.decrypt_and_read


def _tolerant_decrypt_and_read(infile, passphrase):
    sessions = json.loads(_decrypt_and_read(infile, passphrase))
    for session in sessions:
        if isinstance(session, dict) and not session.get("sender_claimed_keys"):
            session["sender_claimed_keys"] = {"ed25519": ""}
    return json.dumps(sessions).encode()


_olm_machine.decrypt_and_read = _tolerant_decrypt_and_read

# History. Some homeservers (tuwunel) list joined rooms with an empty timeline
# and no prev_batch token, so PgUp never fetched anything. Start from the
# current sync token instead, fetch backlog_limit events per request instead
# of 10, and stop asking once the start of the room is reached (the fallback
# would otherwise fetch the newest messages again).
from matrix.server import MatrixServer


def _patched_room_get_messages(self, room_id):
    if not self.connected or not self.client.logged_in:
        return False
    room_buffer = self.find_room_from_id(room_id)
    if room_buffer.backlog_pending:
        return False
    verbose = _opt_on("verbose_history")
    if getattr(room_buffer, "history_complete", False):
        if verbose:
            room_buffer.weechat_buffer.info("start of the room reached")
        return False
    token = room_buffer.prev_batch or self.next_batch
    if not token:
        if verbose:
            room_buffer.weechat_buffer.info(
                "no history token yet, retry after the next sync"
            )
        return False
    room_buffer.prev_batch = token
    uuid, request = self.client.room_messages(
        room_id, token, limit=_opt_int("backlog_limit", 1, 500)
    )
    room_buffer.backlog_pending = True
    self.backlog_queue[uuid] = room_id
    self.send_or_queue(request)
    return True


MatrixServer.room_get_messages = _patched_room_get_messages

_handle_backlog_response = MatrixServer.handle_backlog_response


def _patched_backlog_response(self, response):
    room_id = self.backlog_queue.get(response.uuid)
    _handle_backlog_response(self, response)
    if room_id and (not response.chunk or not response.end):
        try:
            room_buffer = self.find_room_from_id(room_id)
        except KeyError:
            return
        room_buffer.history_complete = True
        room_buffer.weechat_buffer.info("start of the room reached")


MatrixServer.handle_backlog_response = _patched_backlog_response

# Late keys. The plugin decrypts events only as they arrive, so lines printed
# as "Unable to decrypt" stayed that way after /olm import or after a room key
# arrived later. Retry them in both cases.
import matrix.commands as _commands
from nio import EncryptionError
from nio.events import ForwardedRoomKeyEvent, MegolmEvent, RoomKeyEvent


def _redecrypt_room(server, room_buffer):
    for event in list(room_buffer.undecrypted_events):
        try:
            decrypted = server.client.decrypt_event(event)
        except EncryptionError:
            continue
        if decrypted and not isinstance(decrypted, MegolmEvent):
            room_buffer.undecrypted_events.remove(event)
            room_buffer.replace_undecrypted_line(decrypted)


_olm_import_command = _commands.olm_import_command


def _import_and_redecrypt(server, args):
    _olm_import_command(server, args)
    for room_buffer in server.room_buffers.values():
        _redecrypt_room(server, room_buffer)


_commands.olm_import_command = _import_and_redecrypt

_handle_sync = MatrixServer._handle_sync


def _patched_handle_sync(self, response):
    _handle_sync(self, response)
    for event in response.to_device_events:
        if isinstance(event, (RoomKeyEvent, ForwardedRoomKeyEvent)):
            try:
                self.decrypt_printed_messages(event)
            except EncryptionError:
                pass


MatrixServer._handle_sync = _patched_handle_sync

# Unverified devices. With trust_unverified on, room keys are always shared
# with unverified devices. Forcing the flag on the first send is not enough:
# when a device has no Olm session yet the plugin claims keys, queues the
# message and shares again from the KeysClaim response with the flag it
# stored on the first pass, which dropped the queue with "Untrusted devices
# found in room". So force it at share time too.
_room_send_message = MatrixServer.room_send_message


def _patched_room_send_message(
    self, room_buffer, formatted, msgtype="m.text",
    ignore_unverified_devices=False, in_reply_to_event_id="",
):
    return _room_send_message(
        self, room_buffer, formatted, msgtype,
        ignore_unverified_devices or _opt_on("trust_unverified"),
        in_reply_to_event_id,
    )


MatrixServer.room_send_message = _patched_room_send_message

_share_group_session = MatrixServer.share_group_session


def _patched_share_group_session(
    self, room_id, ignore_missing_sessions=False,
    ignore_unverified_devices=False,
):
    return _share_group_session(
        self, room_id, ignore_missing_sessions,
        ignore_unverified_devices or _opt_on("trust_unverified"),
    )


MatrixServer.share_group_session = _patched_share_group_session

# /crosssign. Interactive verification is unusable with many current clients
# (some cancel this plugin's legacy SAS flow), so cross-sign this device
# directly: fetch the self-signing key from secret storage, decrypt it with
# the recovery key or passphrase (m.secret_storage.v1.aes-hmac-sha2), sign
# this device and upload the signature. Other clients then show the device
# as verified.
import base64
import hashlib
import hmac
import re

import olm
from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.Protocol.KDF import HKDF
from nio.api import Api
from nio.client.http_client import RequestInfo
from nio.crypto.device import OlmDevice
from nio.responses import Response

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_SSK = "m.cross_signing.self_signing"


def _b58decode(text):
    n = 0
    for char in text:
        index = _B58.find(char)
        if index < 0:
            raise ValueError("invalid character in recovery key")
        n = n * 58 + index
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return b"\x00" * (len(text) - len(text.lstrip("1"))) + raw


def _decode_recovery_key(text):
    text = "".join(text.split())
    raw = _b58decode(text)
    if len(raw) != 35 or raw[:2] != b"\x8b\x01":
        raise ValueError("not a recovery key")
    parity = 0
    for byte in raw:
        parity ^= byte
    if parity:
        raise ValueError("recovery key parity mismatch, check for typos")
    return raw[2:34]


def _b64decode(text):
    return base64.b64decode(text + "=" * (-len(text) % 4))


def _aes_ctr(key, iv, data):
    cipher = AES.new(
        key, AES.MODE_CTR,
        nonce=iv[:8], initial_value=int.from_bytes(iv[8:], "big"),
    )
    return cipher.decrypt(data)


def _derive(key, name):
    derived = HKDF(key, 64, b"\x00" * 8, SHA256, context=name.encode())
    return derived[:32], derived[32:]


def _check_key(key, info):
    """Check a secret storage key against the key description's iv/mac."""
    if "iv" not in info or "mac" not in info:
        return True
    aes_key, mac_key = _derive(key, "")
    zeros = _aes_ctr(aes_key, _b64decode(info["iv"]), b"\x00" * 32)
    mac = hmac.new(mac_key, zeros, hashlib.sha256).digest()
    return hmac.compare_digest(mac, _b64decode(info["mac"]))


def _decrypt_secret(enc, key, name):
    aes_key, mac_key = _derive(key, name)
    ciphertext = _b64decode(enc["ciphertext"])
    mac = hmac.new(mac_key, ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, _b64decode(enc["mac"])):
        raise ValueError("wrong recovery key or passphrase")
    return _aes_ctr(aes_key, _b64decode(enc["iv"]), ciphertext).decode()


def _seed_from_secret(text):
    """Clients store the key as a raw base64 seed or as a JSON key object."""
    try:
        obj = json.loads(text)
        if isinstance(obj, str):
            obj = json.loads(obj)
        if isinstance(obj, dict) and obj.get("keys"):
            return _b64decode(next(iter(obj["keys"].values())))
    except ValueError:
        pass
    return _b64decode(text.strip())


class _CrossSignResponse(Response):
    @classmethod
    def from_dict(cls, parsed_dict):
        response = cls()
        response.data = parsed_dict
        return response


_CROSSSIGN_PENDING = {}


class _CrossSign:
    def __init__(self, server, secret):
        self.server = server
        self.client = server.client
        self.secret = secret
        self.key = None
        self.ssk = None

    def request(self, method, parts, body, handler):
        path = Api._build_path(parts, {"access_token": self.client.access_token})
        api = ((method, path) if body is None
               else (method, path, json.dumps(body)))
        uuid, data = self.client._send(
            self.client._build_request(api), RequestInfo(_CrossSignResponse)
        )
        _CROSSSIGN_PENDING[uuid] = (self, handler)
        self.server.send(data)

    def account_data(self, event_type, handler):
        self.request(
            "GET", ["user", self.client.user_id, "account_data", event_type],
            None, handler,
        )

    def done(self):
        self.secret = self.key = self.ssk = None
        for uuid, (job, _) in list(_CROSSSIGN_PENDING.items()):
            if job is self:
                del _CROSSSIGN_PENDING[uuid]

    def fail(self, message):
        self.done()
        self.server.error("crosssign: {}".format(message))

    def start(self):
        try:
            self.key = _decode_recovery_key(self.secret)
        except ValueError:
            # Not a recovery key: treat it as the passphrase.
            self.account_data("m.secret_storage.default_key", self.on_default)
            return
        self.account_data(_SSK, self.on_ssk)

    def on_default(self, response):
        key_id = response.data.get("key")
        if response.status_code != 200 or not key_id:
            return self.fail("no secret storage key on this account")
        self.account_data("m.secret_storage.key." + key_id, self.on_desc)

    def on_desc(self, response):
        info = response.data
        pp = info.get("passphrase") or {}
        if response.status_code != 200 or pp.get("algorithm") != "m.pbkdf2":
            return self.fail(
                "not a recovery key, and secret storage has no passphrase"
            )
        self.server.info("crosssign: deriving key from passphrase...")
        bits = pp.get("bits", 256)
        for length in sorted({bits // 8, 32}, key=lambda n: n != bits // 8):
            key = hashlib.pbkdf2_hmac(
                "sha512", self.secret.encode(), pp["salt"].encode(),
                pp["iterations"], length,
            )
            if _check_key(key, info):
                self.key = key
                break
        if self.key is None:
            return self.fail("wrong passphrase")
        self.account_data(_SSK, self.on_ssk)

    def on_ssk(self, response):
        data = response.data
        if response.status_code != 200 or not data.get("encrypted"):
            return self.fail("no self-signing key, is cross-signing set up?")
        try:
            enc = next(iter(data["encrypted"].values()))
            self.ssk = _seed_from_secret(_decrypt_secret(enc, self.key, _SSK))
        except (ValueError, KeyError, TypeError) as e:
            return self.fail(str(e) or "cannot decrypt the self-signing key")
        self.request(
            "POST", ["keys", "query"],
            {"device_keys": {self.client.user_id: []}}, self.on_keys,
        )

    def on_keys(self, response):
        user_id, device_id = self.client.user_id, self.client.device_id
        published = (response.data.get("self_signing_keys") or {}).get(user_id)
        if response.status_code != 200 or not published:
            return self.fail("no published self-signing key for this account")
        pub = next(iter(published["keys"].values()))
        try:
            signing = olm.PkSigning(self.ssk)
        except (ValueError, olm.PkSigningError) as e:
            return self.fail("bad self-signing key: {}".format(e))
        if not hmac.compare_digest(signing.public_key, pub):
            return self.fail("key does not match the published one")
        # nio never stores this device, take it from the query response.
        try:
            own = response.data["device_keys"][user_id][device_id]
            payload = {k: own[k]
                       for k in ("algorithms", "keys", "device_id", "user_id")}
            keys = payload["keys"]
            self.device = OlmDevice(
                user_id, device_id,
                {"ed25519": keys["ed25519:" + device_id],
                 "curve25519": keys["curve25519:" + device_id]},
                display_name=(own.get("unsigned") or {}).get(
                    "device_display_name", ""),
            )
        except KeyError:
            return self.fail("this device is missing from the keys query")
        payload["signatures"] = {user_id: {
            "ed25519:" + pub: signing.sign(Api.to_canonical_json(payload)),
        }}
        self.request(
            "POST", ["keys", "signatures", "upload"],
            {user_id: {device_id: payload}}, self.on_upload,
        )

    def on_upload(self, response):
        if response.status_code != 200 or response.data.get("failures"):
            return self.fail("upload failed: {}".format(response.data))
        self.client.verify_device(self.device)
        self.done()
        self.server.info("Device {} cross-signed and verified.".format(
            self.device.device_id))
        W.bar_item_update("buffer_modes")
        W.bar_item_update("matrix_modes")


_SEC_REF = re.compile(r"^\$\{sec\.data\.[\w.-]+\}$")


def _crosssign_cb(data, buffer, args):
    args = args.strip()
    for server in SERVERS.values():
        if buffer not in server.buffers.values() and buffer != server.server_buffer:
            continue
        if not server.connected or not server.client.logged_in:
            server.error("crosssign: not logged in")
        elif not args:
            server.error("crosssign: give the recovery key or passphrase, "
                         "see /help crosssign")
        elif any(job.server is server for job, _ in _CROSSSIGN_PENDING.values()):
            server.error("crosssign: already running")
        else:
            secret = args
            if _SEC_REF.match(args):
                secret = W.string_eval_expression(args, {}, {}, {})
                if not secret:
                    server.error("crosssign: {} is empty".format(args))
                    return W.WEECHAT_RC_OK
            elif len(args) >= 2 and args[0] == args[-1] and args[0] in "'\"":
                secret = args[1:-1]
            _CrossSign(server, secret).start()
        return W.WEECHAT_RC_OK
    W.prnt("", "{}crosssign: run it in a matrix buffer".format(
        W.prefix("error")))
    return W.WEECHAT_RC_OK


W.hook_command(
    "crosssign",
    "cross-sign this device with the recovery key or passphrase",
    "<recovery-key|passphrase|${sec.data.name}>",
    "Fetches the self-signing key from secret storage, signs this device "
    "and uploads the signature, so other clients see it as verified. Run it "
    "in a matrix buffer.\n\n"
    "A typed secret is masked and kept out of the input history. To keep "
    "it out of the input line entirely, store it first:\n"
    "  /secure set ssss <recovery key>\n"
    "  /crosssign ${sec.data.ssss}\n"
    "  /secure del ssss",
    "",
    "_crosssign_cb",
    "",
)

# Mask a typed secret in the input line and keep it out of the history.
_CROSSSIGN_INPUT = re.compile(r"^(/crosssign\s+)(\S.*)$")


def _hide_crosssign_cb(data, modifier, modifier_data, string):
    match = _CROSSSIGN_INPUT.match(string)
    if not match or _SEC_REF.match(match.group(2).strip()):
        return string
    if modifier == "history_add":
        return match.group(1).rstrip()
    return match.group(1) + "*" * len(match.group(2))


W.hook_modifier("input_text_display", "_hide_crosssign_cb", "")
W.hook_modifier("history_add", "_hide_crosssign_cb", "")

_handle_response = MatrixServer.handle_response


def _patched_handle_response(self, response):
    if isinstance(response, _CrossSignResponse):
        job, handler = _CROSSSIGN_PENDING.pop(response.uuid, (None, None))
        if handler:
            try:
                handler(response)
            except Exception as e:
                job.fail("unexpected error: {!r}".format(e))
        return
    _handle_response(self, response)


MatrixServer.handle_response = _patched_handle_response
