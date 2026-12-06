import asyncio
import tempfile
from pathlib import Path

import cbor2
import pytest

from src.dht.kbucket import Contact
from src.dht.record import NodeRecord, make_record
from src.dht.routing import RoutingTable
from src.dht.storage import RecordStorage
from src.dht.rpc import RpcManager
from src.identity.keys import generate_identity, node_id
from src.transport.frame import Frame, read_frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE


async def _serve(reader, writer, storage, routing, k):
    try:
        frame = await read_frame(reader)
        if frame.type == MsgType.STORE_REQUEST:
            rec = NodeRecord.from_bytes(frame.payload)
            ok, reason = storage.put(rec)
            payload = cbor2.dumps({"ok": ok, "reason": reason}, canonical=True)
            resp = Frame(PROTOCOL_VERSION, MsgType.STORE_RESPONSE, FLAG_RESPONSE, frame.request_id, payload)
            writer.write(resp.encode())
            await writer.drain()
        elif frame.type == MsgType.FIND_VALUE_REQUEST:
            req = cbor2.loads(frame.payload)
            rec = storage.get(bytes(req["key"]))
            if rec is not None:
                payload = cbor2.dumps({"found": True, "record": rec.to_bytes()}, canonical=True)
            else:
                closest = routing.closest(bytes(req["key"]), n=k)
                contacts = [{"id": c.node_id.hex(), "host": c.host, "port": c.port} for c in closest]
                payload = cbor2.dumps({"found": False, "contacts": contacts}, canonical=True)
            resp = Frame(PROTOCOL_VERSION, MsgType.FIND_VALUE_RESPONSE, FLAG_RESPONSE, frame.request_id, payload)
            writer.write(resp.encode())
            await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()
        await writer.wait_closed()


@pytest.mark.asyncio
async def test_find_value_after_holder_failure():
    with tempfile.TemporaryDirectory() as d:
        key = generate_identity(Path(d) / "k.ed25519")
        nid = node_id(key)
        rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1)

    key_hash = rec.record_key()

    servers = []
    storages = []
    ports = []

    for i in range(3):
        st = RecordStorage()
        rt = RoutingTable(b"\x00" * 32, k=3)
        server = await asyncio.start_server(
            lambda r, w, s=st, rt=rt: _serve(r, w, s, rt, 3), "127.0.0.1", 0
        )
        port = server.sockets[0].getsockname()[1]
        servers.append(server)
        storages.append(st)
        ports.append(port)

    rpc = RpcManager(local_id=b"\x01" * 32, local_port=0)

    for port in ports:
        contact = Contact(nid, "127.0.0.1", port)
        ok = await rpc.store(contact, rec.to_bytes())
        assert ok, f"Failed to store on port {port}"

    # "Убиваем" один сервер
    servers[1].close()
    await servers[1].wait_closed()

    routing = RoutingTable(b"\x02" * 32, k=3)
    for i, port in enumerate(ports):
        if i == 1: continue
        routing.add(Contact(nid, "127.0.0.1", port))

    found_rec = None
    for contact in routing.closest(key_hash, n=3):
        try:
            kind, value = await rpc.find_value(contact, key_hash)
            if kind == "record":
                found_rec = value
                break
        except Exception:
            continue

    assert found_rec is not None
    assert found_rec.node_id == rec.node_id
    assert found_rec.sequence_number == 1

    for s in servers:
        if s is not None:
            s.close()
            await s.wait_closed()