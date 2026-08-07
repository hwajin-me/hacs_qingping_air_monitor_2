"""Opt-in read-only test against a physical Qingping Air Monitor 2."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import struct
import time

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.live_device]

PROPERTIES = (
    (3, 1),
    (3, 4),
    (3, 5),
    (3, 7),
    (3, 8),
    (3, 9),
    (10, 2),
    (11, 1),
)


def _live_config():
    token = os.getenv("QINGPING_DEVICE_TOKEN")
    if not token:
        pytest.skip("QINGPING_DEVICE_TOKEN is not set")
    if len(token) != 32:
        pytest.fail("QINGPING_DEVICE_TOKEN must be 32 hexadecimal characters")
    return {
        "host": os.getenv("QINGPING_DEVICE_HOST", "10.10.110.35"),
        "token": token,
        "did": os.getenv("QINGPING_DEVICE_DID"),
        "source_ip": os.getenv("QINGPING_SOURCE_IP", ""),
    }


def _open_socket(source_ip: str):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if source_ip:
        sock.bind((source_ip, 0))
    sock.settimeout(8)
    return sock


def _discover(sock, host: str):
    hello = bytes.fromhex("21310020" + "ff" * 28)
    sock.sendto(hello, (host, 54321))
    data, _ = sock.recvfrom(4096)
    assert len(data) >= 32
    assert data[:2] == b"!1"
    return str(struct.unpack(">Q", data[4:12])[0]), struct.unpack(
        ">I", data[12:16]
    )[0]


def _encrypt_request(token_hex: str, did: str, timestamp: int):
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    token = bytes.fromhex(token_hex)
    key = hashlib.md5(token).digest()
    iv = hashlib.md5(key + token).digest()
    request = {
        "id": int(time.time() * 1000) & 0x7FFFFFFF,
        "from": "ha.qingping_air_monitor_2",
        "method": "get_properties",
        "params": [
            {"did": did, "siid": siid, "piid": piid}
            for siid, piid in PROPERTIES
        ],
    }
    clear = json.dumps(request, separators=(",", ":")).encode()
    padder = padding.PKCS7(algorithms.AES128.block_size).padder()
    padded = padder.update(clear) + padder.finalize()
    encryptor = Cipher(algorithms.AES128(key), modes.CBC(iv)).encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    packet = bytearray(struct.pack(">HHQI16s", 0x2131, 32 + len(encrypted),
                                   int(did), timestamp, token) + encrypted)
    packet[16:32] = hashlib.md5(packet).digest()
    return request["id"], bytes(packet)


def _decrypt_response(token_hex: str, packet: bytes):
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    token = bytes.fromhex(token_hex)
    data = bytearray(packet)
    length = struct.unpack(">H", data[2:4])[0]
    digest = bytes(data[16:32])
    data[16:32] = token
    assert hashlib.md5(data[:length]).digest() == digest
    key = hashlib.md5(token).digest()
    iv = hashlib.md5(key + token).digest()
    decryptor = Cipher(algorithms.AES128(key), modes.CBC(iv)).decryptor()
    padded = decryptor.update(bytes(data[32:length])) + decryptor.finalize()
    unpadder = padding.PKCS7(algorithms.AES128.block_size).unpadder()
    return json.loads((unpadder.update(padded) + unpadder.finalize()).rstrip(b"\0"))


def test_read_all_supported_properties_from_live_device():
    config = _live_config()
    with _open_socket(config["source_ip"]) as sock:
        try:
            discovered_did, device_timestamp = _discover(sock, config["host"])
        except TimeoutError:
            if not config["did"]:
                pytest.fail(
                    "MIoT hello timed out; set QINGPING_DEVICE_DID only if the "
                    "network permits encrypted UDP replies"
                )
            discovered_did = config["did"]
            device_timestamp = int(time.time())

        if config["did"]:
            assert discovered_did == config["did"]
        request_id, packet = _encrypt_request(
            config["token"], discovered_did, device_timestamp
        )
        sock.sendto(packet, (config["host"], 54321))
        response, _ = sock.recvfrom(4096)

    payload = _decrypt_response(config["token"], response)
    assert payload["id"] == request_id
    assert "result" in payload
    returned = {
        (item["siid"], item["piid"]): item
        for item in payload["result"]
    }
    assert set(returned) == set(PROPERTIES)
    assert all(item.get("code") == 0 for item in returned.values())
    assert isinstance(returned[(11, 1)].get("value"), str)
