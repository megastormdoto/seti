import argparse
import asyncio
import csv
import itertools
import json
import random
import time
import uuid
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import cbor2

from src.dht.lookup import iterative_find_node
from src.main import Node
from src.security.e2e import derive_shared_key, encrypt_message, generate_x25519_keypair
from src.security.provision import prepare_identity
from src.security.tls import create_server_context


def elapsed(started):
    return round((time.perf_counter() - started) * 1000, 3)


async def lookup(source, target):
    started = time.perf_counter()
    stats = await iterative_find_node(
        source.nid, target, source.routing.closest(target, source.k),
        source.rpc.find_node, source.k,
    )
    return {
        "target_found": any(contact.node_id == target for contact in stats.result),
        "duration_ms": elapsed(started),
        "iterations": stats.iterations,
        "rpc_count": stats.rpc_count,
        "rpc_errors": stats.timeouts,
    }


async def convergence(nodes, started, seed, rows, tables, run):
    pairs = list(itertools.permutations(range(len(nodes)), 2))
    pairs = random.Random(seed).sample(pairs, 30)
    previous_total = sum(node.routing.total_contacts() for node in nodes)
    consecutive = 0
    for round_number in range(1, 7):
        await asyncio.sleep(1)
        probes = [await lookup(nodes[a], nodes[b].nid) for a, b in pairs]
        total = sum(node.routing.total_contacts() for node in nodes)
        success = sum(probe["target_found"] for probe in probes)
        change = abs(total - previous_total) / max(previous_total, 1)
        consecutive = consecutive + 1 if success >= 29 and change <= 0.1 else 0
        rows.append(dict(run, round=round_number, elapsed_ms=elapsed(started),
                         successful_lookups=success, attempts=len(probes), total_contacts=total,
                         contact_change=round(change, 4), converged=consecutive == 2))
        tables.extend(dict(
            run, round=round_number, node=node.nid.hex(), contacts=node.routing.total_contacts(),
            buckets=json.dumps({i: len(bucket) for i, bucket in enumerate(node.routing.buckets) if len(bucket)}),
        ) for node in nodes)
        if consecutive == 2:
            break
        previous_total = total


async def measure_tunnel(nodes, servers, run, messages, tunnels):
    source = max(nodes, key=lambda node: node.routing.total_contacts())
    contacts = source.routing.closest(source.nid, len(nodes))
    if len(contacts) < 4:
        raise RuntimeError("Need a known destination and three relay candidates")
    destination = next(node for node in nodes if node.nid == contacts[0].node_id)

    def message():
        identifier = uuid.uuid4().bytes
        private, public = generate_x25519_keypair()
        shared = derive_shared_key(private, destination.e2e_pub)
        return identifier, cbor2.dumps({
            "message_id": identifier, "ephemeral_pub": public,
            "ciphertext": encrypt_message(shared, b"SETI benchmark"),
        }, canonical=True)

    def received(identifier):
        return any(item["message_id"] == identifier for item in destination.app_inbox)

    started = time.perf_counter()
    tunnel = await source.build_tunnel(destination.nid, max_relays=2)
    build_ms = elapsed(started)
    if tunnel is None:
        tunnels.append(dict(run, built=False, build_ms=build_ms))
        return
    identifier, payload = message()
    started = time.perf_counter()
    warmed = await source.send_via_tunnel(tunnel, payload) and received(identifier)
    first_delivery_ms = elapsed(started)
    for sample in range(1, 7):
        identifier, payload = message()
        started = time.perf_counter()
        acknowledged = await source.send_via_tunnel(tunnel, payload)
        messages.append(dict(run, sample=sample, duration_ms=elapsed(started),
                             warmed=warmed, delivered=acknowledged and received(identifier)))

    relay = tunnel.path[0].node_id
    server = servers[relay]
    identifier, payload = message()
    started = time.perf_counter()
    server.close()
    await server.wait_closed()
    old_acknowledged = await source.send_via_tunnel(tunnel, payload)
    failure_ms = elapsed(started)
    known_tunnels = set(source.tunnels)
    acknowledged = await source.send_with_recovery(destination.nid, payload)
    recovery_ms = elapsed(started)
    new_routes = [value for key, value in source.tunnels.items() if key not in known_tunnels]
    recovered = (warmed and not old_acknowledged and acknowledged and received(identifier)
                 and any(relay not in {hop.node_id for hop in route.path} for route in new_routes))
    tunnels.append(dict(run, built=True, build_ms=build_ms,
                        first_delivery_ms=first_delivery_ms, first_delivered=warmed,
                        stopped_relay=relay.hex(),
                        old_route_acknowledged=old_acknowledged, failure_ms=failure_ms,
                        recovery_ms=recovery_ms, recovered=recovered))


async def lookup_failure(nodes, servers, run, rows):
    for source, target in itertools.permutations(nodes, 2):
        candidates = source.routing.closest(target.nid, source.k)
        if source.routing.contains(target.nid) or len(candidates) < 2:
            continue
        if any(not servers[contact.node_id].is_serving() for contact in candidates):
            continue
        if not (await lookup(source, target.nid))["target_found"]:
            continue
        stopped = candidates[0].node_id
        servers[stopped].close()
        await servers[stopped].wait_closed()
        observed = await lookup(source, target.nid)
        rows.append(dict(run, initiator=source.nid.hex(), target=target.nid.hex(),
                         stopped_candidate=stopped.hex(), **observed))
        return
    raise RuntimeError("No suitable lookup with a live intermediate candidate")


async def trial(scheme, number, seed, results):
    run = {"scheme": scheme, "trial": number, "seed": seed}
    started = time.perf_counter()
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        states = [root / str(index) for index in range(13)]
        bundle = root / "trusted.pem"
        bundle.write_bytes(b"".join(prepare_identity(state)[1].read_bytes() for state in states))
        nodes = [Node(state, 0, trust_bundle=bundle) for state in states]
        servers = {}
        async with AsyncExitStack() as stack:
            for node in nodes:
                context = create_server_context(node.cert_path, node.tls_key_path, bundle)
                server = await stack.enter_async_context(
                    await asyncio.start_server(node.handle_conn, "127.0.0.1", 0, ssl=context)
                )
                servers[node.nid] = server
                node.port = node.rpc.local_port = server.sockets[0].getsockname()[1]
            for index in range(1, len(nodes)):
                predecessor = nodes[0 if scheme == "star" else index - 1]
                await nodes[index].bootstrap("127.0.0.1", predecessor.port)
            await convergence(nodes, started, seed, results["convergence"], results["routing_tables"], run)
            await measure_tunnel(nodes, servers, run, results["messages"], results["tunnels"])
            await lookup_failure(nodes, servers, run, results["lookup_failures"])


async def main(output, seed):
    output.mkdir(parents=True, exist_ok=False)
    results = {name: [] for name in ("convergence", "routing_tables", "messages", "tunnels", "lookup_failures")}
    for scheme in ("star", "ring"):
        for number in range(1, 6):
            await trial(scheme, number, seed + number, results)
    for name, rows in results.items():
        fields = dict.fromkeys(key for row in rows for key in row)
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Measure bootstrap convergence and secure tunnel delivery on loopback.")
    parser.add_argument("output", type=Path, help="New directory for CSV results")
    parser.add_argument("--seed", type=int, default=13, help="Seed for selecting lookup pairs")
    args = parser.parse_args()
    asyncio.run(main(args.output, args.seed))
