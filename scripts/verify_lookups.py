import argparse
import asyncio
import csv
import random
import tempfile
import time
from pathlib import Path

from src.dht.lookup import iterative_find_node
from src.main import Node
from src.security.provision import prepare_identity
from src.security.tls import create_server_context


async def run(scheme, output, seed):
    with tempfile.TemporaryDirectory() as test_dir:
        root = Path(test_dir)
        states = [root / str(index) for index in range(13)]
        bundle = root / "trusted.pem"
        bundle.write_bytes(b"".join(prepare_identity(state)[1].read_bytes() for state in states))
        nodes = [Node(state, 0, trust_bundle=bundle) for state in states]
        servers = []
        try:
            for node in nodes:
                context = create_server_context(node.cert_path, node.tls_key_path, bundle)
                server = await asyncio.start_server(node.handle_conn, "127.0.0.1", 0, ssl=context)
                servers.append(server)
                node.port = node.rpc.local_port = server.sockets[0].getsockname()[1]
            for index in range(1, len(nodes)):
                predecessor = nodes[0 if scheme == "star" else index - 1]
                await nodes[index].bootstrap("127.0.0.1", predecessor.port)

            pairs = [(source, candidate) for source in nodes for candidate in nodes if source is not candidate]
            random.Random(seed).shuffle(pairs)
            rows = []
            for source, target in pairs:
                if source.routing.contains(target.nid):
                    continue
                initial = source.routing.closest(target.nid, source.k)
                if not initial:
                    continue
                started = time.perf_counter()
                stats = await iterative_find_node(source.nid, target.nid, initial, source.rpc.find_node, source.k)
                rows.append({
                    "scheme": scheme,
                    "seed": seed,
                    "lookup_id": stats.lookup_id,
                    "initiator_node_id": source.nid.hex(),
                    "target_node_id": target.nid.hex(),
                    "initiator_contacts_before": source.routing.total_contacts(),
                    "target_in_initiator_before": False,
                    "iters": stats.iterations,
                    "rpc_count": stats.rpc_count,
                    "timeouts": stats.timeouts,
                    "target_found": any(contact.node_id == target.nid for contact in stats.result),
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                    "trace": "|".join(" ".join(peer.hex() for peer in iteration) for iteration in stats.trace),
                })
                if len(rows) == 30:
                    break
            if len(rows) < 30:
                raise RuntimeError(f"Only {len(rows)} eligible lookups")
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            print(f"{scheme}: {sum(row['target_found'] for row in rows)}/{len(rows)} lookups")
        finally:
            for server in servers:
                server.close()
            await asyncio.gather(*(server.wait_closed() for server in servers))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scheme", choices=["star", "ring"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=13)
    args = parser.parse_args()
    asyncio.run(run(args.scheme, args.output, args.seed))
