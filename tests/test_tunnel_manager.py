from src.dht.kbucket import Contact
from src.tunnel.manager import (
    Tunnel, TunnelState, select_relays, build_path, new_tunnel,
)


def rid(b: int) -> bytes:
    return bytes([b]) * 32


def test_select_relays_no_duplicates():
    self_id = rid(0)
    dest_id = rid(1)
    candidates = [
        Contact(rid(10), "h", 1),
        Contact(rid(11), "h", 2),
        Contact(rid(10), "h", 3),   # дубликат node_id
        Contact(rid(12), "h", 4),
    ]
    relays = select_relays(candidates, exclude_ids=[self_id, dest_id], count=3)
    assert len(relays) == 3
    ids = [r.node_id for r in relays]
    assert len(set(ids)) == 3


def test_build_path_excludes_self_and_dest():
    self_id = rid(0)
    dest_id = rid(1)
    candidates = [
        Contact(rid(10), "h", 1),
        Contact(self_id, "h", 2),    # self — исключён
        Contact(dest_id, "h", 3),    # dest — исключён
        Contact(rid(11), "h", 4),
    ]
    path = build_path(self_id, dest_id, candidates, min_relays=2, max_relays=3)
    assert path is not None
    ids = [c.node_id for c in path]
    assert self_id not in ids
    assert dest_id not in ids
    assert len(ids) >= 2


def test_build_path_too_few_candidates():
    self_id = rid(0)
    dest_id = rid(1)
    candidates = [Contact(rid(10), "h", 1)]
    path = build_path(self_id, dest_id, candidates, min_relays=2, max_relays=3)
    assert path is None


def test_new_tunnel_building_state_and_id():
    self_id = rid(0)
    dest_id = rid(1)
    candidates = [Contact(rid(10), "h", 1), Contact(rid(11), "h", 2)]
    t = new_tunnel(self_id, dest_id, candidates, min_relays=2, max_relays=3)
    assert t is not None
    assert t.state == TunnelState.BUILDING
    assert len(t.path) == 2
    assert len(t.tunnel_id) == 16
    assert t.max_hops == 4


def test_tunnel_state_transitions():
    t = Tunnel(
        tunnel_id=b"\x01" * 16,
        path=[],
        destination_id=rid(1),
        state=TunnelState.ACTIVE,
    )
    t.mark_degraded()
    assert t.state == TunnelState.DEGRADED
    t.mark_dead()
    assert t.state == TunnelState.DEAD