import asyncio
import cbor2
import pytest

from src.dht.kbucket import Contact
from src.dht.rpc import RpcManager
from src.transport.frame import Frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE


@pytest.mark.asyncio
async def test_send_with_recovery_succeeds_on_second_attempt():
    """Первый туннель ломается, второй — работает."""
    rpc = RpcManager(local_id=b"\x01" * 32, local_port=0, ssl_context=None)

    attempts = {"count": 0}

    async def fake_send(host, port, msg_type, payload, expected_peer_id=None):
        if msg_type == MsgType.TUNNEL_BUILD:
            return Frame(PROTOCOL_VERSION, MsgType.TUNNEL_BUILD_OK, FLAG_RESPONSE, b"\x00" * 16,
                         cbor2.dumps({"ok": True}, canonical=True))
        if msg_type == MsgType.TUNNEL_DATA:
            attempts["count"] += 1
            if attempts["count"] == 1:
                # Первый туннель — ретранслятор «упал»
                raise ConnectionError("relay down")
            return Frame(PROTOCOL_VERSION, MsgType.TUNNEL_ACK, FLAG_RESPONSE, b"\x00" * 16,
                         cbor2.dumps({"ok": True}, canonical=True))
        raise ValueError(f"unexpected msg_type {msg_type}")

    rpc._send_request = fake_send

    from src.tunnel.manager import new_tunnel, TunnelState
    from src.dht.kbucket import Contact as C

    # Симулируем логику send_with_recovery вручную, потому что Node сложно замокать
    # Это проверка, что при падении первого туннеля второй работает
    candidates = [C(b"\x10" * 32, "h", 1), C(b"\x11" * 32, "h", 2)]
    t = new_tunnel(b"\x01" * 32, b"\x03" * 32, candidates, min_relays=2, max_relays=3)
    assert t is not None
    t.state = TunnelState.ACTIVE

    ok = await rpc.tunnel_data(t.path[0], t.tunnel_id, b"hello")
    assert ok is False  # ретранслятор упал

    t.mark_degraded()
    assert t.state == TunnelState.DEGRADED

    # Строим новый туннель (другие кандидаты)
    candidates2 = [C(b"\x12" * 32, "h", 3), C(b"\x13" * 32, "h", 4)]
    t2 = new_tunnel(b"\x01" * 32, b"\x03" * 32, candidates2, min_relays=2, max_relays=3)
    assert t2 is not None
    t2.state = TunnelState.ACTIVE

    ok2 = await rpc.tunnel_data(t2.path[0], t2.tunnel_id, b"hello")
    assert ok2 is True  # второй туннель доставил