import asyncio
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

from src.dht.kbucket import Contact
from src.dht.xor import distance_int


class TunnelState(Enum):
    BUILDING = "BUILDING"
    ACTIVE = "ACTIVE"
    DEGRADED = "DEGRADED"
    CLOSING = "CLOSING"
    DEAD = "DEAD"


@dataclass
class Tunnel:
    tunnel_id: bytes
    path: List[Contact]           # [relay1, relay2, ...] — без инициатора и получателя
    destination_id: bytes
    state: TunnelState = TunnelState.BUILDING
    max_hops: int = 4
    ttl: float = 300.0
    created_at: float = 0.0

    def is_active(self) -> bool:
        return self.state == TunnelState.ACTIVE

    def mark_degraded(self) -> None:
        if self.state == TunnelState.ACTIVE:
            self.state = TunnelState.DEGRADED

    def mark_dead(self) -> None:
        self.state = TunnelState.DEAD


def select_relays(
    candidates: List[Contact],
    exclude_ids: List[bytes],
    count: int,
) -> List[Contact]:
    """Выбирает `count` различных контактов, исключая `exclude_ids`,
    без повторов. Возвращает меньше, если кандидатов не хватает.
    """
    seen = set(exclude_ids)
    result: List[Contact] = []
    for c in candidates:
        if c.node_id in seen:
            continue
        seen.add(c.node_id)
        result.append(c)
        if len(result) == count:
            break
    return result


def build_path(
    self_id: bytes,
    dest_id: bytes,
    candidates: List[Contact],
    min_relays: int = 2,
    max_relays: int = 3,
) -> Optional[List[Contact]]:
    """Строит цепочку ретрансляторов: [self -> relay1 -> relay2 -> ... -> dest].

    Возвращает список ретрансляторов (без self и dest), либо None,
    если недостаточно кандидатов.
    """
    exclude = [self_id, dest_id]
    # Сортируем по XOR-удалённости от dest, чтобы ретрансляторы были «рядом» с получателем
    sorted_candidates = sorted(candidates, key=lambda c: distance_int(c.node_id, dest_id))
    relays = select_relays(sorted_candidates, exclude, max_relays)
    if len(relays) < min_relays:
        return None
    return relays


def new_tunnel(
    self_id: bytes,
    dest_id: bytes,
    candidates: List[Contact],
    min_relays: int = 2,
    max_relays: int = 3,
    max_hops: int = 4,
) -> Optional[Tunnel]:
    path = build_path(self_id, dest_id, candidates, min_relays, max_relays)
    if path is None:
        return None
    return Tunnel(
        tunnel_id=uuid.uuid4().bytes,
        path=path,
        destination_id=dest_id,
        max_hops=max_hops,
    )