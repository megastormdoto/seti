import asyncio
import os
import uuid
import ssl
from pathlib import Path

import cbor2

from src.identity.keys import load_identity, generate_identity, node_id
from src.transport.replay import ReplayWindow
from src.transport.frame import (
    Frame, read_frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE, FrameError,
)
from src.dht.kbucket import Contact
from src.dht.routing import RoutingTable
from src.dht.lookup import iterative_find_node
from src.dht.rpc import RpcManager
from src.dht.record import NodeRecord
from src.dht.storage import RecordStorage
from src.security.certs import generate_self_signed_cert
from src.security.tls import create_server_context, create_client_context


class Node:
    def __init__(self, state_dir: Path, port: int, k: int = 3):
        self.state_dir = state_dir
        self.port = port
        self.k = k

        key_path = state_dir / "node_key.ed25519"
        self.key = load_identity(key_path) if key_path.exists() else generate_identity(key_path)
        self.nid = node_id(self.key)

        # Генерация TLS сертификатов
        self.cert_path = state_dir / "node.pem"
        self.tls_key_path = state_dir / "node_tls_key.pem"
        if not self.cert_path.exists() or not self.tls_key_path.exists():
            generate_self_signed_cert(self.key, self.nid, self.cert_path, self.tls_key_path)

        self.routing = RoutingTable(self.nid, k=self.k)

        # Настройка SSL контекста для клиента (доверяем всем, проверка NodeID в RPC)
        self.client_ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.client_ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        self.client_ssl_ctx.check_hostname = False
        self.client_ssl_ctx.verify_mode = ssl.CERT_NONE
        self.client_ssl_ctx.load_cert_chain(certfile=str(self.cert_path), keyfile=str(self.tls_key_path))

        self.rpc = RpcManager(
            local_id=self.nid,
            local_port=self.port,
            ssl_context=self.client_ssl_ctx
        )

        # Хранилище DHT-записей
        self.storage = RecordStorage(ttl_max=300.0)

    async def handle_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        tag = self.nid.hex()[:8]
        replay = ReplayWindow()  # Окно защиты от replay для текущей сессии
        try:
            while True:
                frame = await read_frame(reader)

                # Защита от replay: если request_id уже видели в этой сессии — отбрасываем
                if not replay.check_and_add(frame.request_id):
                    print(f"[{tag}] REPLAY DETECTED: request_id {frame.request_id.hex()[:8]} — dropping")
                    continue

                if frame.type == MsgType.PING:
                    payload = cbor2.dumps({"node_id": self.nid.hex()}, canonical=True)
                    resp = Frame(PROTOCOL_VERSION, MsgType.PONG, FLAG_RESPONSE, frame.request_id, payload)
                    writer.write(resp.encode())
                    await writer.drain()

                elif frame.type == MsgType.FIND_NODE_REQUEST:
                    req = cbor2.loads(frame.payload)
                    target = req["target"]
                    sender = req.get("sender")

                    if sender:
                        try:
                            sender_contact = Contact(
                                node_id=bytes.fromhex(sender["id"]),
                                host=sender["host"],
                                port=sender["port"]
                            )
                            self.routing.add(sender_contact)
                        except Exception as e:
                            print(f"[{tag}] error adding sender: {e}")

                    closest = self.routing.closest(target, n=self.k)
                    if self.nid != target:
                        closest.append(Contact(self.nid, "127.0.0.1", self.port))

                    resp_contacts = [{"id": c.node_id.hex(), "host": c.host, "port": c.port} for c in closest[:self.k]]
                    payload = cbor2.dumps({"contacts": resp_contacts}, canonical=True)
                    resp = Frame(PROTOCOL_VERSION, MsgType.FIND_NODE_RESPONSE, FLAG_RESPONSE, frame.request_id, payload)
                    writer.write(resp.encode())
                    await writer.drain()

                elif frame.type == MsgType.STORE_REQUEST:
                    try:
                        rec = NodeRecord.from_bytes(frame.payload)
                        ok, reason = self.storage.put(rec)
                    except Exception as e:
                        ok, reason = False, f"decode_error: {e}"

                    payload = cbor2.dumps({"ok": ok, "reason": reason}, canonical=True)
                    resp = Frame(PROTOCOL_VERSION, MsgType.STORE_RESPONSE, FLAG_RESPONSE, frame.request_id, payload)
                    writer.write(resp.encode())
                    await writer.drain()

                elif frame.type == MsgType.FIND_VALUE_REQUEST:
                    req = cbor2.loads(frame.payload)
                    key = bytes(req["key"])
                    rec = self.storage.get(key)

                    if rec is not None:
                        payload = cbor2.dumps({"found": True, "record": rec.to_bytes()}, canonical=True)
                    else:
                        closest = self.routing.closest(key, n=self.k)
                        contacts = [{"id": c.node_id.hex(), "host": c.host, "port": c.port} for c in closest]
                        payload = cbor2.dumps({"found": False, "contacts": contacts}, canonical=True)

                    resp = Frame(PROTOCOL_VERSION, MsgType.FIND_VALUE_RESPONSE, FLAG_RESPONSE, frame.request_id,
                                 payload)
                    writer.write(resp.encode())
                    await writer.drain()

                else:
                    print(f"[{tag}] unknown type 0x{frame.type:02x} from {peer}")

        except (asyncio.IncompleteReadError, ConnectionResetError, FrameError) as e:
            pass
        except Exception as e:
            import traceback
            print(f"[{tag}] conn error: {type(e).__name__}: {e}")
            traceback.print_exc()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def bootstrap(self, peer_host: str, peer_port: int):
        tag = self.nid.hex()[:8]
        print(f"[{tag}] bootstrapping from {peer_host}:{peer_port}")
        try:
            reader, writer = await asyncio.open_connection(peer_host, peer_port, ssl=self.client_ssl_ctx)
            rid = uuid.uuid4().bytes
            writer.write(Frame(PROTOCOL_VERSION, MsgType.PING, 0, rid, b"").encode())
            await writer.drain()
            resp = await read_frame(reader)
            writer.close()
            await writer.wait_closed()

            data = cbor2.loads(resp.payload)
            peer_id = bytes.fromhex(data["node_id"])

            contact = Contact(peer_id, peer_host, peer_port)
            self.routing.add(contact)
            print(f"[{tag}] added bootstrap contact {peer_id.hex()[:8]}")

            print(f"[{tag}] starting self-lookup...")
            stats = await iterative_find_node(
                local_id=self.nid,
                target=self.nid,
                initial_contacts=[contact],
                rpc_find_node=self.rpc.find_node,
                k=self.k
            )
            for c in stats.result:
                if c.node_id != self.nid:
                    self.routing.add(c)
            print(f"[{tag}] self-lookup done: {stats.iterations} iters, {stats.rpc_count} RPCs")

        except Exception as e:
            print(f"[{tag}] bootstrap failed: {e}")

    def find_target(self, target_hex: str) -> bytes:
        if len(target_hex) == 64:
            return bytes.fromhex(target_hex)
        for b in self.routing.buckets:
            for c in b.contacts():
                if c.node_id.hex().startswith(target_hex):
                    return c.node_id
        print(f"Warning: {target_hex} not in table, padding with zeros")
        return bytes.fromhex(target_hex.ljust(64, '0'))

    async def put_record(self, rec, r: int = 3) -> bool:
        key = rec.record_key()
        self.storage.put(rec)
        candidates = self.routing.closest(key, n=r)
        candidates = [c for c in candidates if c.node_id != self.nid]

        if not candidates:
            print(f"[{self.nid.hex()[:8]}] put_record: no candidates in routing table")
            return False

        results = await asyncio.gather(
            *[self.rpc.store(c, rec.to_bytes()) for c in candidates],
            return_exceptions=True
        )
        ok_count = sum(1 for r in results if r is True)
        print(f"[{self.nid.hex()[:8]}] put_record: {ok_count}/{len(candidates)} replicas confirmed")
        return ok_count >= min(2, len(candidates))

    async def get_record(self, key: bytes) -> NodeRecord | None:
        rec = self.storage.get(key)
        if rec is not None:
            return rec

        candidates = self.routing.closest(key, n=self.k)
        if not candidates:
            return None

        for c in candidates:
            try:
                kind, value = await self.rpc.find_value(c, key)
                if kind == "record":
                    if value.is_valid():
                        self.storage.put(value)
                        return value
            except Exception as e:
                print(f"[{self.nid.hex()[:8]}] get_record: RPC to {c.node_id.hex()[:8]} failed: {e}")
                continue
        return None

    async def cli(self):
        tag = self.nid.hex()[:8]
        await asyncio.sleep(1)
        while True:
            try:
                cmd = await asyncio.get_running_loop().run_in_executor(None, input, "")
                if not cmd.strip(): continue

                if cmd.startswith("find "):
                    target_hex = cmd.split()[1].strip()
                    target_id = self.find_target(target_hex)
                    print(f"[{tag}] looking up {target_id.hex()[:8]}...")

                    stats = await iterative_find_node(
                        local_id=self.nid,
                        target=target_id,
                        initial_contacts=self.routing.closest(target_id, self.k),
                        rpc_find_node=self.rpc.find_node,
                        k=self.k
                    )
                    print(
                        f"[{tag}] found {len(stats.result)} nodes in {stats.iterations} iters, {stats.rpc_count} RPCs:")
                    for c in stats.result:
                        print(f"  - {c.node_id.hex()[:8]} at {c.host}:{c.port}")

                elif cmd == "table":
                    print(f"[{tag}] routing table: {self.routing.total_contacts()} contacts")
                    for i, b in enumerate(self.routing.buckets):
                        if len(b) > 0:
                            print(f"  bucket {i}: {[c.node_id.hex()[:8] for c in b.contacts()]}")
                    print(f"[{tag}] storage contains {len(self.storage)} records")

                elif cmd == "id":
                    print(f"Full ID: {self.nid.hex()}")

                elif cmd == "help":
                    print("Commands: table, id, find <prefix_or_full_id>")
            except Exception as e:
                print(f"CLI error: {e}")

    async def run(self):
        # Создаем серверный SSL контекст
        srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        srv_ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        srv_ctx.load_cert_chain(certfile=str(self.cert_path), keyfile=str(self.tls_key_path))

        # Сервер принимает любой сертификат (проверка NodeID делается в RPC)
        srv_ctx.verify_mode = ssl.CERT_NONE

        server = await asyncio.start_server(self.handle_conn, "0.0.0.0", self.port, ssl=srv_ctx)
        tag = self.nid.hex()[:8]
        print(f"[{tag}] listening on :{self.port} (TLS 1.3)")
        print(f"[{tag}] Type 'help' for commands")

        async with server:
            peers = os.environ.get("BOOTSTRAP_PEERS", "")
            for peer in peers.split(","):
                peer = peer.strip()
                if not peer: continue
                host, _, p = peer.partition(":")
                asyncio.create_task(self.bootstrap(host, int(p)))

            asyncio.create_task(self.cli())
            await asyncio.Event().wait()


async def main():
    state_dir = Path(os.environ.get("STATE_DIR", "state"))
    port = int(os.environ.get("PORT", "7000"))
    k = int(os.environ.get("K_BUCKET_SIZE", "3"))

    node = Node(state_dir, port, k)
    try:
        await node.run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    asyncio.run(main())