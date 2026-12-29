# weechat-matrix 0.3.0 (unmaintained since 2023) with local fixes.
#
# WeeChat runs every Python script in its own interpreter, so the fixes have
# to be in the same file as the plugin: run the installed script here, then
# patch what it just defined. The installed file is read at every start, so a
# package update needs nothing here.
#
# 1. A transaction id that this client did not generate arrived on a timeline
#    event (seen with tuwunel). The plugin takes every transaction id for one
#    of its own UUIDs and either raises "badly formed hexadecimal UUID
#    string" in the sync callback, stopping the sync loop, or silently drops
#    messages sent by this user's other clients (which also use UUID ids).
#    Only keep ids that match a message this WeeChat actually sent.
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
    transaction_id = getattr(event, "transaction_id", None)
    if transaction_id:
        keep = False
        try:
            uuid = (transaction_id if isinstance(transaction_id, UUID)
                    else UUID(transaction_id))
            keep = (uuid in self.sent_messages_queue
                    or uuid in self.printed_before_ack_queue)
        except (ValueError, TypeError):
            pass
        if not keep:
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

# Incremental syncs (seen with tuwunel) list joined rooms with an empty
# timeline and no prev_batch token, so PgUp silently refuses to fetch
# history. The current sync token is a valid starting point for /messages.
from matrix.server import MatrixServer

_room_get_messages = MatrixServer.room_get_messages


def _fixed_room_get_messages(self, room_id):
    room_buffer = self.find_room_from_id(room_id)
    if not room_buffer.prev_batch:
        room_buffer.prev_batch = self.next_batch
    fetched = _room_get_messages(self, room_id)
    if not fetched:
        self.info(
            "History fetch for {} skipped: connected={}, logged_in={}, "
            "fetch pending={}, no token={}".format(
                room_id, self.connected, self.client.logged_in,
                room_buffer.backlog_pending, not room_buffer.prev_batch,
            )
        )
    return fetched


MatrixServer.room_get_messages = _fixed_room_get_messages

_handle_backlog_response = MatrixServer.handle_backlog_response


def _fixed_handle_backlog_response(self, response):
    _handle_backlog_response(self, response)
    if not response.chunk:
        self.info("No older messages returned for {}".format(response.room_id))


MatrixServer.handle_backlog_response = _fixed_handle_backlog_response

# Sending fails with OlmTrustError when the room contains unverified
# devices, and interactive verification is not an option with some
# clients. Always share room keys ignoring unverified devices instead of
# dropping the message. This must be forced at share time, not only on a
# synchronous retry: when a device has no Olm session yet, the first
# share attempt raises EncryptionError, the plugin claims keys and
# queues the message, and the later KeysClaim response re-shares using
# the stored ignore flag (False on the first pass), which clears the
# queue with "Untrusted devices found in room".
from nio.exceptions import OlmTrustError

_room_send_message = MatrixServer.room_send_message


def _room_send_message_trust(
    self, room_buffer, formatted, msgtype="m.text",
    ignore_unverified_devices=False, in_reply_to_event_id="",
):
    try:
        return _room_send_message(
            self, room_buffer, formatted, msgtype,
            True, in_reply_to_event_id,
        )
    except OlmTrustError:
        room_buffer.error(
            "Unverified devices in room, sharing keys with them anyway."
        )
        return _room_send_message(
            self, room_buffer, formatted, msgtype, True, in_reply_to_event_id,
        )


MatrixServer.room_send_message = _room_send_message_trust

_share_group_session = MatrixServer.share_group_session


def _share_group_session_trust(
    self, room_id, ignore_missing_sessions=False,
    ignore_unverified_devices=False,
):
    return _share_group_session(
        self, room_id, ignore_missing_sessions, True,
    )


MatrixServer.share_group_session = _share_group_session_trust

# Imported keys and late room keys never re-decrypt lines already printed:
# the plugin only decrypts events as they arrive. Decrypt the stored
# undecrypted events again after an import and whenever a room key arrives.
from nio import EncryptionError
from nio.events import MegolmEvent, RoomKeyEvent


def _redecrypt_printed(server, room_buffer):
    for event in list(room_buffer.undecrypted_events):
        try:
            decrypted = server.client.decrypt_event(event)
        except EncryptionError:
            continue
        if decrypted and not isinstance(decrypted, MegolmEvent):
            room_buffer.undecrypted_events.remove(event)
            room_buffer.replace_undecrypted_line(decrypted)


import matrix.commands as _commands

_olm_import_command = _commands.olm_import_command


def _import_and_redecrypt(server, args):
    _olm_import_command(server, args)
    for room_buffer in server.room_buffers.values():
        _redecrypt_printed(server, room_buffer)


_commands.olm_import_command = _import_and_redecrypt

_handle_sync = MatrixServer._handle_sync


def _fixed_handle_sync(self, response):
    _handle_sync(self, response)
    for event in response.to_device_events:
        if isinstance(event, RoomKeyEvent):
            try:
                self.decrypt_printed_messages(event)
            except EncryptionError:
                pass


MatrixServer._handle_sync = _fixed_handle_sync

# Cross-sign this device with the account recovery key or the secret
# storage passphrase. The plugin has no secret storage support, so fetch
# the cross-signing keys from account data, decrypt them
# (m.secret_storage.v1.aes-hmac-sha2), sign this device with the
# self-signing key and upload the signature. Other clients then see this
# device as verified. Usage: /crosssign <recovery key or passphrase>
import base64
import hashlib
import hmac

import olm
from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.Protocol.KDF import HKDF, PBKDF2
from nio.api import Api
from nio.client.http_client import RequestInfo
from nio.crypto.device import OlmDevice
from nio.responses import Response

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58decode(text):
    n = 0
    for char in text:
        index = _B58.find(char)
        if index < 0:
            raise ValueError(
                "invalid character {!r} in recovery key".format(char)
            )
        n = n * 58 + index
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return b"\x00" * (len(text) - len(text.lstrip("1"))) + raw


def _decode_recovery_key(text):
    text = "".join(text.split()).strip("'\"")
    raw = _b58decode(text)
    if len(raw) != 35 or raw[:2] != b"\x8b\x01":
        raise ValueError(
            "not a recovery key ({} chars, expected 48 starting with Es)".format(
                len(text)
            )
        )
    parity = 0
    for byte in raw:
        parity ^= byte
    if parity:
        raise ValueError("recovery key parity mismatch")
    return raw[2:34]


def _b64decode(text):
    return base64.b64decode(text + "=" * (-len(text) % 4))


def _decrypt_secret(enc, key, name):
    derived = HKDF(key, 64, b"\x00" * 8, SHA256, context=name.encode())
    ciphertext = _b64decode(enc["ciphertext"])
    mac = hmac.new(derived[32:], ciphertext, hashlib.sha256).digest()
    if mac != _b64decode(enc["mac"]):
        raise ValueError("bad MAC, wrong recovery key?")
    iv = _b64decode(enc["iv"])
    cipher = AES.new(
        derived[:32], AES.MODE_CTR,
        nonce=iv[:8], initial_value=int.from_bytes(iv[8:], "big"),
    )
    return cipher.decrypt(ciphertext).decode()


class _CrossSignResponse(Response):
    @classmethod
    def from_dict(cls, parsed_dict):
        response = cls()
        response.data = parsed_dict
        return response


_CROSSSIGN_PENDING = {}


def _crosssign_request(server, method, parts, body=None):
    client = server.client
    path = Api._build_path(parts, {"access_token": client.access_token})
    api = (method, path) if body is None else (method, path, json.dumps(body))
    request = client._build_request(api)
    uuid, data = client._send(request, RequestInfo(_CrossSignResponse))
    server.send(data)
    return uuid


class _CrossSign:
    def __init__(self, server, text):
        self.server = server
        self.text = text
        self.key = None
        self.device = None

    def fail(self, message):
        self.server.error("crosssign: {}".format(message))

    def start(self):
        try:
            self.key = _decode_recovery_key(self.text)
        except ValueError:
            self._passphrase = self.text.strip().strip("'\"")
            uuid = _crosssign_request(
                self.server, "GET",
                ["user", self.server.client.user_id, "account_data",
                 "m.secret_storage.default_key"],
            )
            _CROSSSIGN_PENDING[uuid] = self._on_default_key
            return
        self._fetch_ssk()

    def _on_default_key(self, response):
        key_id = response.data.get("key")
        if response.status_code != 200 or not key_id:
            self.fail("no secret storage default key found")
            return
        uuid = _crosssign_request(
            self.server, "GET",
            ["user", self.server.client.user_id, "account_data",
             "m.secret_storage.key." + key_id],
        )
        _CROSSSIGN_PENDING[uuid] = self._on_key_description

    def _on_key_description(self, response):
        info = response.data
        pp = info.get("passphrase") or {}
        if response.status_code != 200 or pp.get("algorithm") != "m.pbkdf2":
            self.fail("secret storage key is not passphrase-based")
            return
        salt = pp["salt"].encode()
        iterations = pp["iterations"]
        bits = [pp.get("bits", 256)]
        if bits[0] != 256:
            bits.append(256)
        for num_bits in bits:
            key = PBKDF2(
                self._passphrase.encode(), salt, dkLen=num_bits // 8,
                count=iterations,
                prf=lambda p, s: hmac.new(p, s, hashlib.sha512).digest(),
            )
            if "iv" not in info or "mac" not in info:
                self.key = key
                break
            derived = HKDF(key, 64, b"\x00" * 8, SHA256, context=b"")
            iv = _b64decode(info["iv"])
            cipher = AES.new(
                derived[:32], AES.MODE_CTR,
                nonce=iv[:8], initial_value=int.from_bytes(iv[8:], "big"),
            )
            check = hmac.new(
                derived[32:], cipher.encrypt(b"\x00" * 32), hashlib.sha256
            ).digest()
            if check == _b64decode(info["mac"]):
                self.key = key
                break
        if self.key is None:
            self.fail("wrong passphrase")
            return
        self._fetch_ssk()

    def _fetch_ssk(self):
        uuid = _crosssign_request(
            self.server, "GET",
            ["user", self.server.client.user_id, "account_data",
             "m.cross_signing.self_signing"],
        )
        _CROSSSIGN_PENDING[uuid] = self._on_ssk

    def _on_ssk(self, response):
        data = response.data
        if response.status_code != 200 or "encrypted" not in data:
            self.fail("self-signing key not found, is cross-signing set up?")
            return
        enc = next(iter(data["encrypted"].values()))
        try:
            self._ssk_text = _decrypt_secret(
                enc, self.key, "m.cross_signing.self_signing"
            )
        except (ValueError, KeyError) as e:
            self.fail(str(e))
            return
        uuid = _crosssign_request(
            self.server, "POST", ["keys", "query"],
            {"device_keys": {self.server.client.user_id: []}},
        )
        _CROSSSIGN_PENDING[uuid] = self._on_keys_query

    def _on_keys_query(self, response):
        client = self.server.client
        published = (response.data.get("self_signing_keys") or {}).get(
            client.user_id
        )
        if response.status_code != 200 or not published:
            self.fail("no published self-signing key for this account")
            return
        pub = next(iter(published["keys"].values()))
        # Clients store the secret either as a JSON key object or as the
        # raw base64 seed. Accept both.
        seed = None
        try:
            obj = json.loads(self._ssk_text)
            if isinstance(obj, str):
                obj = json.loads(obj)
            if isinstance(obj, dict) and "keys" in obj:
                seed = _b64decode(next(iter(obj["keys"].values())))
        except (ValueError, KeyError, StopIteration):
            pass
        if seed is None:
            try:
                seed = _b64decode(self._ssk_text.strip())
            except ValueError:
                self.fail("unrecognized self-signing secret format")
                return
        try:
            signing = olm.PkSigning(seed)
        except (ValueError, olm.PkSigningError) as e:
            self.fail("bad self-signing key: {}".format(e))
            return
        if signing.public_key != pub:
            self.fail("key does not match the published self-signing key")
            return
        # nio never stores our own device, take it from the query response
        try:
            published_device = response.data["device_keys"][
                client.user_id
            ][client.device_id]
            payload = {
                k: published_device[k]
                for k in ("algorithms", "keys", "device_id", "user_id")
            }
        except KeyError:
            self.fail("own device not returned by the keys query")
            return
        keys = payload["keys"]
        self.device = OlmDevice(
            client.user_id, client.device_id,
            {
                "ed25519": keys["ed25519:" + client.device_id],
                "curve25519": keys["curve25519:" + client.device_id],
            },
            display_name=(published_device.get("unsigned") or {}).get(
                "device_display_name", ""
            ),
        )
        payload["signatures"] = {
            client.user_id: {
                "ed25519:" + pub:
                    signing.sign(Api.to_canonical_json(payload)),
            }
        }
        uuid = _crosssign_request(
            self.server, "POST", ["keys", "signatures", "upload"],
            {client.user_id: {self.device.device_id: payload}},
        )
        _CROSSSIGN_PENDING[uuid] = self._on_upload

    def _on_upload(self, response):
        data = response.data
        if response.status_code != 200 or data.get("failures"):
            self.fail("signature upload failed: {}".format(data))
            return
        self.server.client.verify_device(self.device)
        self.server.info(
            "Device {} cross-signed and marked verified.".format(
                self.device.device_id
            )
        )
        W.bar_item_update("buffer_modes")
        W.bar_item_update("matrix_modes")


def _crosssign_cb(data, buffer, args):
    for server in SERVERS.values():
        if buffer in server.buffers.values() or buffer == server.server_buffer:
            if not server.connected or not server.client.logged_in:
                server.error("crosssign: not logged in")
                return W.WEECHAT_RC_OK
            if not args.strip():
                server.error("crosssign: give the recovery key or passphrase")
                return W.WEECHAT_RC_OK
            _CrossSign(server, args).start()
            return W.WEECHAT_RC_OK
    W.prnt("", "{}crosssign: run it in a matrix buffer".format(
        W.prefix("error")))
    return W.WEECHAT_RC_OK


W.hook_command(
    "crosssign",
    "Cross-sign this device with the recovery key or secret storage passphrase",
    "<recovery-key|passphrase>",
    "Fetches the cross-signing keys from secret storage, signs this "
    "device with the self-signing key and uploads the signature, so "
    "other clients see this device as verified.",
    "",
    "_crosssign_cb",
    "",
)

_handle_response = MatrixServer.handle_response


def _fixed_handle_response(self, response):
    if isinstance(response, _CrossSignResponse):
        handler = _CROSSSIGN_PENDING.pop(response.uuid, None)
        if handler:
            handler(response)
        return
    _handle_response(self, response)


MatrixServer.handle_response = _fixed_handle_response

_unload = matrix_unload_cb


def matrix_unload_cb():
    weechat.config_write(G.CONFIG._ptr)
    return _unload()
