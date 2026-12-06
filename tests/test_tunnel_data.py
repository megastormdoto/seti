import asyncio
import cbor2
import pytest

from src.dht.kbucket import Contact
from src.dht.rpc import RpcManager
from src.transport.frame import Frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE


@pytest.mark.asyncio
async def test_tunnel_data_ack():
    """TUNNEL_DATA отправляется, приходит TUNNEL_ACK — успех."""
    rpc = RpcManager(local_id=b"\x01" * 32, local_port=0, ssl_context=None)

    async def fake_send(host, port, msg_type, payload, expected_peer_id=None):
        assert msg_type == MsgType.TUNNEL_DATA
        resp_payload = cbor2.dumps({"ok": True, "forwarded": True}, canonical=True)
        return Frame(PROTOCOL_VERSION, MsgType.TUNNEL_ACK, FLAG_RESPONSE, b"\x00" * 16, resp_payload)

    rpc._send_request = fake_send

    contact = Contact(b"\x02" * 32, "127.0.0.1", 7001)
    ok = await rpc.tunnel_data(contact, b"\xaa" * 16, b"hello")
    assert ok is True


@pytest.mark.asyncio
async def test_app_message_ack():
    """APP_MESSAGE отправляется, приходит APP_ACK — успех."""
    rpc = RpcManager(local_id=b"\x01" * 32, local_port=0, ssl_context=None)

    async def fake_send(host, port, msg_type, payload, expected_peer_id=None):
        assert msg_type == MsgType.APP_MESSAGE
        resp_payload = cbor2.dumps({"ok": True}, canonical=True)
        return Frame(PROTOCOL_VERSION, MsgType.APP_ACK, FLAG_RESPONSE, b"\x00" * 16, resp_payload)

    rpc._send_request = fake_send

    contact = Contact(b"\x02" * 32, "127.0.0.1", 7001)
    payload = cbor2.dumps({"message_id": b"\xbb" * 16, "text": "hi"}, canonical=True)
    ok = await rpc.app_message(contact, payload)
    assert ok is True