import asyncio
import ssl
import uuid

import cbor2
import pytest

from src.dht.kbucket import Contact
from src.dht.lookup import iterative_find_node
from src.dht.record import make_record
from src.main import Node
from src.security.e2e import derive_shared_key, encrypt_message, generate_x25519_keypair
from src.security.provision import prepare_identity
from src.security.tls import create_server_context


@pytest.mark.asyncio
async def test_real_nodes_tunnel_delivery_replay_and_recovery(tmp_path, monkeypatch):
    states = [tmp_path / str(index) for index in range(5)]
    bundle = tmp_path / "trusted.pem"
    bundle.write_bytes(b"".join(prepare_identity(state)[1].read_bytes() for state in states))
    monkeypatch.setenv("TLS_TRUST_BUNDLE", str(bundle))
    nodes = [Node(state, 0) for state in states]
    source, destination = nodes[:2]
    servers = []
    try:
        for node in nodes:
            context = create_server_context(node.cert_path, node.tls_key_path, bundle)
            server = await asyncio.start_server(node.handle_conn, "127.0.0.1", 0, ssl=context)
            servers.append(server)
            node.port = node.rpc.local_port = server.sockets[0].getsockname()[1]
        contacts = [Contact(node.nid, "127.0.0.1", node.port) for node in nodes]
        assert await source.rpc.ping(contacts[1])
        assert not await source.rpc.ping(Contact(source.nid, "127.0.0.1", destination.port))

        guest_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        guest_context.check_hostname = False
        guest_context.load_verify_locations(cafile=str(bundle))
        reader, writer = await asyncio.open_connection("127.0.0.1", destination.port, ssl=guest_context)
        try:
            assert await asyncio.wait_for(reader.read(1), timeout=2) == b""
        finally:
            writer.close()
            await writer.wait_closed()

        for contact in contacts[1:]:
            bucket = source.routing.bucket_for(contact.node_id)
            bucket.capacity = 4
            source.routing.add(contact)
        private, public = generate_x25519_keypair()
        shared = derive_shared_key(private, destination.e2e_pub)

        def packet(text):
            return cbor2.dumps({
                "message_id": uuid.uuid4().bytes,
                "ephemeral_pub": public,
                "ciphertext": encrypt_message(shared, text.encode()),
            }, canonical=True)

        marker = "SETI_PCAP_CONTROL_MESSAGE_962FB732"
        first = packet(marker)
        tunnel = await source.build_tunnel(destination.nid, max_relays=2)
        assert tunnel is not None and len(tunnel.path) == 2
        assert await source.send_via_tunnel(tunnel, first)
        assert await source.send_via_tunnel(tunnel, first)
        assert [message["text"] for message in destination.app_inbox] == [marker]
        relay = next(index for index, node in enumerate(nodes) if node.nid == tunnel.path[0].node_id)
        servers[relay].close()
        await servers[relay].wait_closed()
        assert not await source.send_via_tunnel(tunnel, packet("unavailable"))
        assert await source.send_with_recovery(destination.nid, packet("recovered"))
        assert [message["text"] for message in destination.app_inbox] == [marker, "recovered"]
        assert all(not node.app_inbox for node in nodes[2:])
    finally:
        for server in servers:
            server.close()
        await asyncio.gather(*(server.wait_closed() for server in servers))


@pytest.mark.asyncio
@pytest.mark.parametrize("trial", range(5))
async def test_lookup_and_replicated_record_survive_bootstrap_shutdown(tmp_path, trial):
    states = [tmp_path / str(index) for index in range(5)]
    bundle = tmp_path / "trusted.pem"
    bundle.write_bytes(b"".join(prepare_identity(state)[1].read_bytes() for state in states))
    nodes = [Node(state, 0, trust_bundle=bundle) for state in states]
    bootstrap, source, owner, *others = nodes
    servers = []
    try:
        for node in nodes:
            context = create_server_context(node.cert_path, node.tls_key_path, bundle)
            server = await asyncio.start_server(node.handle_conn, "127.0.0.1", 0, ssl=context)
            servers.append(server)
            node.port = node.rpc.local_port = server.sockets[0].getsockname()[1]
        for node in others:
            await node.bootstrap("127.0.0.1", bootstrap.port)
        await owner.bootstrap("127.0.0.1", others[0].port)
        await source.bootstrap("127.0.0.1", others[0].port)
        record = make_record(owner.key, [f"127.0.0.1:{owner.port}"], sequence_number=trial)
        replica_nodes = [bootstrap, *others]
        replicas = [Contact(node.nid, "127.0.0.1", node.port) for node in replica_nodes]
        assert all(await asyncio.gather(*(owner.rpc.store(contact, record.to_bytes()) for contact in replicas)))
        assert all(node.storage.get(record.record_key()) == record for node in replica_nodes)
        servers[0].close()
        await servers[0].wait_closed()
        assert not await owner.rpc.ping(replicas[0])

        initial = [
            contact for contact in source.routing.closest(owner.nid, 13)
            if contact.node_id not in {owner.nid, bootstrap.nid}
        ]
        assert initial
        stats = await iterative_find_node(source.nid, owner.nid, initial, source.rpc.find_node, source.k)
        assert stats.rpc_count >= 1
        assert any(contact.node_id == owner.nid for contact in stats.result)
        assert await source.get_record(record.record_key()) == record
    finally:
        for server in servers:
            server.close()
        await asyncio.gather(*(server.wait_closed() for server in servers))
