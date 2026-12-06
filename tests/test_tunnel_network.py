import asyncio
import cbor2
import pytest
from unittest.mock import AsyncMock, MagicMock

from src.dht.kbucket import Contact
from src.dht.rpc import RpcManager
from src.transport.frame import Frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE


@pytest.mark.asyncio
async def test_tunnel_build_success():
    """Инициатор шлёт TUNNEL_BUILD, получает BUILD_OK."""
    rpc = RpcManager(local_id=b"\x01" * 32, local_port=0, ssl_context=None)

    # Подменяем _send_request
    async def fake_send(host, port, msg_type, payload, expected_peer_id=None):
        assert msg_type == MsgType.TUNNEL_BUILD
        resp_payload = cbor2.dumps({"ok": True}, canonical=True)
        return Frame(PROTOCOL_VERSION, MsgType.TUNNEL_BUILD_OK, FLAG_RESPONSE, b"\x00" * 16, resp_payload)

    rpc._send_request = fake_send

    contact = Contact(b"\x02" * 32, "127.0.0.1", 7001)
    ok = await rpc.tunnel_build(contact, {
        "tunnel_id": b"\xaa" * 16,
        "path": [{"id": b"\x02".hex() * 32, "host": "127.0.0.1", "port": 7001}],
        "index": 0,
        "destination_id": b"\x03" * 32,
    })
    assert ok is True


@pytest.mark.asyncio
async def test_tunnel_build_failure():
    rpc = RpcManager(local_id=b"\x01" * 32, local_port=0, ssl_context=None)

    async def fake_send(host, port, msg_type, payload, expected_peer_id=None):
        resp_payload = cbor2.dumps({"ok": False, "reason": "test"}, canonical=True)
        return Frame(PROTOCOL_VERSION, MsgType.TUNNEL_BUILD_FAIL, FLAG_RESPONSE, b"\x00" * 16, resp_payload)

    rpc._send_request = fake_send

    contact = Contact(b"\x02" * 32, "127.0.0.1", 7001)
    ok = await rpc.tunnel_build(contact, {
        "tunnel_id": b"\xaa" * 16,
        "path": [],
        "index": 0,
        "destination_id": b"\x03" * 32,
    })
    assert ok is False