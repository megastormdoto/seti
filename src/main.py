import asyncio
import os
import time
import uuid
from pathlib import Path
from typing import Optional

import cbor2

from src.identity.keys import load_identity, generate_identity, node_id
from src.transport.replay import ReplayWindow
from src.transport.frame import (
    Frame, read_frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE, FrameError,
)
from src.dht.kbucket import Contact
from src.dht.routing import RoutingTable
from src.dht.lookup import iterative_find_node
from src.dht.xor import distance_int
from src.dht.rpc import RpcManager
from src.dht.record import NodeRecord, make_record
from src.dht.storage import RecordStorage
from src.security.certs import generate_self_signed_cert
from src.security.tls import create_server_context, create_client_context, peer_node_id
from src.security.e2e import (
    generate_x25519_keypair, derive_shared_key, encrypt_message, decrypt_message,
)
from src.tunnel.manager import Tunnel, TunnelState, new_tunnel


class Node:
    def __init__(self, state_dir: Path, port: int, k: int = 3, *, trust_bundle: Optional[Path] = None):
        self.state_dir = state_dir
        self.port = port
        self.k = k

        key_path = state_dir / "node_key.ed25519"
        self.key = load_identity(key_path) if key_path.exists() else generate_identity(key_path)
        self.nid = node_id(self.key)

        self.cert_path = state_dir / "node.pem"
        self.tls_key_path = state_dir / "node_tls_key.pem"
        if not self.cert_path.exists() or not self.tls_key_path.exists():
            generate_self_signed_cert(self.key, self.nid, self.cert_path, self.tls_key_path)

        self.routing = RoutingTable(self.nid, k=self.k)

        self.trust_bundle = trust_bundle or Path(os.environ.get("TLS_TRUST_BUNDLE", "trusted-peers.pem"))
        self.client_ssl_ctx = create_client_context(
            self.cert_path, self.tls_key_path, self.trust_bundle,
        )

        self.rpc = RpcManager(
            local_id=self.nid,
            local_port=self.port,
            ssl_context=self.client_ssl_ctx,
            local_host=os.environ.get("ADVERTISE_HOST", "127.0.0.1"),
        )

        self.storage = RecordStorage(ttl_max=300.0)
        self.tunnels = {}
        self.tunnel_predecessors = {}
        self.app_inbox = []
        self.received_messages = ReplayWindow()

        # E2E ключ для прикладных сообщений
        self.e2e_priv, self.e2e_pub = generate_x25519_keypair()

    async def remember_contact(self, contact: Contact):
        oldest = self.routing.add(contact)
        if oldest is None:
            return
        bucket = self.routing.bucket_for(contact.node_id)
        online = await self.rpc.ping(oldest)
        if bucket.contacts() and bucket.contacts()[0] == oldest:
            if online:
                bucket.keep_oldest()
            else:
                bucket.replace_oldest(contact)

    async def maintain_dht(self):
        interval = float(os.environ.get("DHT_MAINTENANCE_INTERVAL", "60"))
        ttl = float(os.environ.get("DHT_RECORD_TTL", "180"))
        if not 0 < interval <= ttl / 2:
            raise ValueError("DHT maintenance interval must be positive and at most half the TTL")
        host = os.environ.get("ADVERTISE_HOST", "127.0.0.1")
        while True:
            contacts = self.routing.closest(self.nid, self.k)
            self.storage.purge_expired()
            for tunnel_id, tunnel in list(self.tunnels.items()):
                if time.monotonic() - tunnel.created_at >= tunnel.ttl:
                    self.tunnels.pop(tunnel_id, None)
                    self.tunnel_predecessors.pop(tunnel_id, None)
            if contacts:
                stats = await iterative_find_node(self.nid, self.nid, contacts, self.rpc.find_node, self.k)
                for contact in stats.result:
                    await self.remember_contact(contact)
                record = make_record(
                    self.key, [f"{host}:{self.port}"], time.time_ns(),
                    ttl=ttl, encryption_public_key=self.e2e_pub,
                )
                await self.put_record(record)
            await asyncio.sleep(interval)

    async def handle_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        tag = self.nid.hex()[:8]
        replay = ReplayWindow()
        try:
            authenticated_id = peer_node_id(writer)
            while True:
                frame = await read_frame(reader)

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
                            if sender_contact.node_id == authenticated_id:
                                await self.remember_contact(sender_contact)
                        except Exception as e:
                            print(f"[{tag}] error adding sender: {e}")

                    closest = self.routing.closest(target, n=self.k)
                    advertised_host = os.environ.get("ADVERTISE_HOST", "127.0.0.1")
                    closest.append(Contact(self.nid, advertised_host, self.port))
                    closest.sort(key=lambda contact: distance_int(target, contact.node_id))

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

                    resp = Frame(PROTOCOL_VERSION, MsgType.FIND_VALUE_RESPONSE, FLAG_RESPONSE, frame.request_id, payload)
                    writer.write(resp.encode())
                    await writer.drain()

                elif frame.type == MsgType.TUNNEL_BUILD:
                    req = cbor2.loads(frame.payload)
                    path = req["path"]
                    index = req["index"]
                    tunnel_id = bytes(req["tunnel_id"])
                    dest_id = bytes(req["destination_id"])

                    dest = req["destination"]
                    route_ids = [hop["id"] for hop in path]
                    if (
                        not 2 <= len(path) <= 4 or not 0 <= index < len(path)
                        or len(set(route_ids)) != len(path)
                        or dest["id"] != dest_id.hex() or dest["id"] in route_ids
                        or path[index]["id"] != self.nid.hex()
                        or (index > 0 and path[index - 1]["id"] != authenticated_id.hex())
                    ):
                        payload = cbor2.dumps({"ok": False, "reason": "wrong_node"}, canonical=True)
                        resp = Frame(PROTOCOL_VERSION, MsgType.TUNNEL_BUILD_FAIL, FLAG_RESPONSE, frame.request_id, payload)
                        writer.write(resp.encode())
                        await writer.drain()
                        continue

                    contacts = [
                        Contact(bytes.fromhex(hop["id"]), hop["host"], hop["port"])
                        for hop in [*path, dest]
                    ]
                    registered = Tunnel(
                        tunnel_id, contacts, dest_id, state=TunnelState.ACTIVE,
                        created_at=time.monotonic(),
                    )
                    if index == len(path) - 1:
                        self.tunnels[tunnel_id] = registered
                        self.tunnel_predecessors[tunnel_id] = authenticated_id
                        payload = cbor2.dumps({"ok": True, "tunnel_id": tunnel_id.hex()}, canonical=True)
                        resp = Frame(PROTOCOL_VERSION, MsgType.TUNNEL_BUILD_OK, FLAG_RESPONSE, frame.request_id, payload)
                        writer.write(resp.encode())
                        await writer.drain()
                        print(f"[{tag}] tunnel {tunnel_id.hex()[:8]} built (last relay)")
                    else:
                        next_hop = path[index + 1]
                        next_contact = Contact(
                            node_id=bytes.fromhex(next_hop["id"]),
                            host=next_hop["host"],
                            port=next_hop["port"],
                        )
                        next_req = {
                            "tunnel_id": tunnel_id,
                            "path": path,
                            "index": index + 1,
                            "destination_id": dest_id,
                            "destination": dest,
                        }
                        ok = await self.rpc.tunnel_build(next_contact, next_req)
                        if ok:
                            self.tunnels[tunnel_id] = registered
                            self.tunnel_predecessors[tunnel_id] = authenticated_id
                            payload = cbor2.dumps({"ok": True, "tunnel_id": tunnel_id.hex()}, canonical=True)
                            resp = Frame(PROTOCOL_VERSION, MsgType.TUNNEL_BUILD_OK, FLAG_RESPONSE, frame.request_id, payload)
                        else:
                            payload = cbor2.dumps({"ok": False, "reason": "next_hop_failed"}, canonical=True)
                            resp = Frame(PROTOCOL_VERSION, MsgType.TUNNEL_BUILD_FAIL, FLAG_RESPONSE, frame.request_id, payload)
                        writer.write(resp.encode())
                        await writer.drain()
                        print(f"[{tag}] tunnel {tunnel_id.hex()[:8]} forwarded to {next_hop['id'][:8]}")

                elif frame.type == MsgType.TUNNEL_DATA:
                    req = cbor2.loads(frame.payload)
                    tunnel_id = bytes(req["tunnel_id"])
                    payload = bytes(req["payload"])

                    tunnel = self.tunnels.get(tunnel_id)
                    if (
                        tunnel is None or not tunnel.is_active()
                        or time.monotonic() - tunnel.created_at >= tunnel.ttl
                        or self.tunnel_predecessors.get(tunnel_id) != authenticated_id
                    ):
                        payload = cbor2.dumps({"ok": False, "reason": "unknown_tunnel"}, canonical=True)
                        resp = Frame(PROTOCOL_VERSION, MsgType.TUNNEL_ACK, FLAG_RESPONSE, frame.request_id, payload)
                        writer.write(resp.encode())
                        await writer.drain()
                        continue

                    relay_ids = [contact.node_id for contact in tunnel.path[:-1]]
                    ok = False
                    if self.nid in relay_ids:
                        index = relay_ids.index(self.nid)
                        next_hop = tunnel.path[index + 1]
                        if index == len(relay_ids) - 1:
                            ok = await self.rpc.app_message(next_hop, payload)
                        else:
                            ok = await self.rpc.tunnel_data(next_hop, tunnel_id, payload)
                    payload = cbor2.dumps({"ok": ok}, canonical=True)

                    resp = Frame(PROTOCOL_VERSION, MsgType.TUNNEL_ACK, FLAG_RESPONSE, frame.request_id, payload)
                    writer.write(resp.encode())
                    await writer.drain()

                elif frame.type == MsgType.APP_MESSAGE:
                    req = cbor2.loads(frame.payload)
                    msg_id = bytes(req["message_id"])
                    ephemeral_pub = bytes(req["ephemeral_pub"])
                    ciphertext = bytes(req["ciphertext"])
                    try:
                        shared = derive_shared_key(self.e2e_priv, ephemeral_pub)
                        plaintext = decrypt_message(shared, ciphertext)
                        text = plaintext.decode()
                        if len(msg_id) != 16:
                            raise ValueError("Invalid message ID")
                        if self.received_messages.check_and_add(msg_id):
                            self.app_inbox.append({"message_id": msg_id, "text": text})
                            print(f"[{tag}] APP_MESSAGE received: {text!r} (id={msg_id.hex()[:8]})")
                        payload = cbor2.dumps({"ok": True, "message_id": msg_id.hex()}, canonical=True)
                    except Exception as e:
                        print(f"[{tag}] APP_MESSAGE decrypt failed: {e}")
                        payload = cbor2.dumps({"ok": False, "reason": "decrypt_failed"}, canonical=True)

                    resp = Frame(PROTOCOL_VERSION, MsgType.APP_ACK, FLAG_RESPONSE, frame.request_id, payload)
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
            try:
                peer_id = peer_node_id(writer)
                rid = uuid.uuid4().bytes
                writer.write(Frame(PROTOCOL_VERSION, MsgType.PING, 0, rid, b"").encode())
                await writer.drain()
                resp = await read_frame(reader)
                if resp.type != MsgType.PONG or resp.request_id != rid:
                    raise ValueError("Invalid bootstrap response")
                if bytes.fromhex(cbor2.loads(resp.payload)["node_id"]) != peer_id:
                    raise ValueError("Bootstrap identity differs from TLS certificate")
            finally:
                writer.close()
                await writer.wait_closed()

            contact = Contact(peer_id, peer_host, peer_port)
            await self.remember_contact(contact)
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
                    await self.remember_contact(c)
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
        return ok_count >= 2

    async def get_record(self, key: bytes) -> Optional[NodeRecord]:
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

    async def get_record_by_node_id(self, node_id_bytes: bytes) -> Optional[NodeRecord]:
        import hashlib
        key = hashlib.sha256(b"node:" + node_id_bytes).digest()
        return await self.get_record(key)

    async def build_tunnel(self, dest_id: bytes, min_relays: int = 2, max_relays: int = 3) -> Optional[Tunnel]:
        candidates = self.routing.closest(dest_id, n=10)
        lookup = await iterative_find_node(self.nid, dest_id, candidates, self.rpc.find_node, self.k)
        destination = next((contact for contact in lookup.result if contact.node_id == dest_id), None)
        if destination is None:
            return None
        available = await asyncio.gather(*(self.rpc.ping(contact) for contact in candidates))
        candidates = [contact for contact, online in zip(candidates, available) if online]
        tunnel = new_tunnel(
            self_id=self.nid,
            dest_id=dest_id,
            candidates=candidates,
            min_relays=min_relays,
            max_relays=max_relays,
        )
        if tunnel is None:
            print(f"[{self.nid.hex()[:8]}] build_tunnel: not enough candidates")
            return None

        full_path = [
            {"id": c.node_id.hex(), "host": c.host, "port": c.port}
            for c in tunnel.path
        ]

        first = tunnel.path[0]
        req = {
            "tunnel_id": tunnel.tunnel_id,
            "path": full_path,
            "destination": {"id": dest_id.hex(), "host": destination.host, "port": destination.port},
            "index": 0,
            "destination_id": dest_id,
        }
        ok = await self.rpc.tunnel_build(first, req)
        if ok:
            tunnel.created_at = time.monotonic()
            tunnel.state = TunnelState.ACTIVE
            self.tunnels[tunnel.tunnel_id] = tunnel
            print(f"[{self.nid.hex()[:8]}] tunnel {tunnel.tunnel_id.hex()[:8]} ACTIVE")
            return tunnel
        else:
            tunnel.mark_dead()
            print(f"[{self.nid.hex()[:8]}] tunnel {tunnel.tunnel_id.hex()[:8]} BUILD FAILED")
            return None

    async def send_via_tunnel(self, tunnel: Tunnel, payload: bytes) -> bool:
        if not tunnel.is_active() or time.monotonic() - tunnel.created_at >= tunnel.ttl:
            print(f"[{self.nid.hex()[:8]}] send_via_tunnel: tunnel not active")
            return False
        first = tunnel.path[0]
        return await self.rpc.tunnel_data(first, tunnel.tunnel_id, payload)

    async def send_with_recovery(self, dest_id: bytes, payload: bytes, max_attempts: int = 2) -> bool:
        for attempt in range(max_attempts):
            tunnel = await self.build_tunnel(dest_id)
            if tunnel is None:
                print(f"[{self.nid.hex()[:8]}] send_with_recovery: build failed (attempt {attempt + 1})")
                continue

            ok = await self.send_via_tunnel(tunnel, payload)
            if ok:
                print(f"[{self.nid.hex()[:8]}] send_with_recovery: delivered via tunnel {tunnel.tunnel_id.hex()[:8]} (attempt {attempt + 1})")
                return True

            tunnel.mark_degraded()
            print(f"[{self.nid.hex()[:8]}] send_with_recovery: tunnel {tunnel.tunnel_id.hex()[:8]} DEGRADED, rebuilding...")
            self.tunnels.pop(tunnel.tunnel_id, None)

        print(f"[{self.nid.hex()[:8]}] send_with_recovery: failed after {max_attempts} attempts")
        return False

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
                    print(f"[{tag}] found {len(stats.result)} nodes in {stats.iterations} iters, {stats.rpc_count} RPCs:")
                    for c in stats.result:
                        print(f"  - {c.node_id.hex()[:8]} at {c.host}:{c.port}")

                elif cmd.startswith("tunnel "):
                    target_hex = cmd.split()[1].strip()
                    target_id = self.find_target(target_hex)
                    t = await self.build_tunnel(target_id)
                    if t:
                        print(f"[{tag}] built tunnel {t.tunnel_id.hex()[:8]} via {[c.node_id.hex()[:8] for c in t.path]}")
                    else:
                        print(f"[{tag}] tunnel build failed")

                elif cmd.startswith("msg "):
                    parts = cmd.split(maxsplit=2)
                    if len(parts) < 3:
                        print("Usage: msg <prefix> <text>")
                        continue
                    target_hex, text = parts[1], parts[2]
                    target_id = self.find_target(target_hex)

                    rec = await self.get_record_by_node_id(target_id)
                    if rec is None or not rec.encryption_public_key:
                        print(f"[{tag}] no encryption key for {target_id.hex()[:8]}")
                        continue

                    eph_priv, eph_pub = generate_x25519_keypair()
                    shared = derive_shared_key(eph_priv, rec.encryption_public_key)
                    ciphertext = encrypt_message(shared, text.encode())

                    msg_id = uuid.uuid4().bytes
                    payload = cbor2.dumps(
                        {"message_id": msg_id, "ephemeral_pub": eph_pub, "ciphertext": ciphertext},
                        canonical=True,
                    )
                    ok = await self.send_with_recovery(target_id, payload)
                    print(f"[{tag}] message {msg_id.hex()[:8]} sent: {ok}")

                elif cmd == "table":
                    print(f"[{tag}] routing table: {self.routing.total_contacts()} contacts")
                    for i, b in enumerate(self.routing.buckets):
                        if len(b) > 0:
                            print(f"  bucket {i}: {[c.node_id.hex()[:8] for c in b.contacts()]}")
                    print(f"[{tag}] storage contains {len(self.storage)} records")
                    print(f"[{tag}] tunnels: {[tid.hex()[:8] for tid in self.tunnels]}")

                elif cmd == "id":
                    print(f"Full ID: {self.nid.hex()}")

                elif cmd == "inbox":
                    for m in self.app_inbox:
                        print(f"  {m['message_id'].hex()[:8]}: {m['text']!r}")

                elif cmd == "help":
                    print("Commands: table, id, find <prefix>, tunnel <prefix>, msg <prefix> <text>, inbox")
            except EOFError:
                return
            except Exception as e:
                print(f"CLI error: {e}")

    async def run(self):
        srv_ctx = create_server_context(self.cert_path, self.tls_key_path, self.trust_bundle)

        server = await asyncio.start_server(self.handle_conn, "0.0.0.0", self.port, ssl=srv_ctx)
        tag = self.nid.hex()[:8]
        print(f"[{tag}] listening on :{self.port} (TLS 1.3 mTLS)")
        print(f"[{tag}] Type 'help' for commands")

        async with server:
            peers = os.environ.get("BOOTSTRAP_PEERS", "")
            for peer in peers.split(","):
                peer = peer.strip()
                if not peer: continue
                host, _, p = peer.partition(":")
                asyncio.create_task(self.bootstrap(host, int(p)))

            tasks = [asyncio.create_task(self.cli()), asyncio.create_task(self.maintain_dht())]
            try:
                await tasks[1]
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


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
