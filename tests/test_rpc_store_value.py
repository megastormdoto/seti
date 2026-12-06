import asyncio
import tempfile
from pathlib import Path

import cbor2
import pytest

from src.dht.kbucket import Contact
from src.dht.record import NodeRecord, make_record
from src.dht.routing import RoutingTable
from src.dht.rpc import RpcManager
from src.dht.storage import RecordStorage
from src.identity.keys import generate_identity, node_id
from src.transport.frame import (
    Frame, read_frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE,
)


async def _serve_once(reader, writer, storage, routing, k):
    frame = await read_frame(reader)

    if frame.type == MsgType.STORE_REQUEST:
        rec = NodeRecord.from_bytes(frame.payload)
        ok, reason = storage.put(rec)
        payload = cbor2.dumps({"ok": ok, "reason": reason}, canonical=True)
        resp = Frame(PROTOCOL_VERSION, MsgType.STORE_RESPONSE,
                     FLAG_RESPONSE, frame.request_id, payload)
        writer.write(resp.encode())
        await writer.drain()

    elif frame.type == MsgType.FIND_VALUE_REQUEST:
        req = cbor2.loads(frame.payload)
        rec = storage.get(bytes(req["key"]))
        if rec is not None:
            payload = cbor2.dumps(
                {"found": True, "record": rec.to_bytes()}, canonical=True
            )
        else:
            closest = routing.closest(bytes(req["key"]), n=k)
            contacts = [
                {"id": c.node_id.hex(), "host": c.host, "port": c.port}
                for c in closest
            ]
            payload = cbor2.dumps(
                {"found": False, "contacts": contacts}, canonical=True
            )
        resp = Frame(PROTOCOL_VERSION, MsgType.FIND_VALUE_RESPONSE,
                     FLAG_RESPONSE, frame.request_id, payload)
        writer.write(resp.encode())
        await writer.drain()

    writer.close()
    await writer.wait_closed()


@pytest.mark.asyncio
async def test_store_then_find_value_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        key = generate_identity(Path(d) / "k.ed25519")
        nid = node_id(key)
        rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1)

    st = RecordStorage()
    rt = RoutingTable(nid, k=3)

    server = await asyncio.start_server(
        lambda r, w: _serve_once(r, w, st, rt, 3), "127.0.0.1", 0
    )
    port = server.sockets[0].getsockname()[1]

    rpc = RpcManager(local_id=b"\x01" * 32, local_port=0)
    host_contact = Contact(nid, "127.0.0.1", port)

    ok = await rpc.store(host_contact, rec.to_bytes())
    assert ok

    kind, value = await rpc.find_value(host_contact, rec.record_key())
    assert kind == "record"
    assert isinstance(value, NodeRecord)
    assert value.node_id == rec.node_id
    assert value.sequence_number == 1

    server.close()
    await server.wait_closed()