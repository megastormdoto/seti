import asyncio
import uuid
from dataclasses import dataclass, field
from typing import List, Callable, Awaitable
from src.dht.kbucket import Contact
from src.dht.xor import distance_int

ALPHA = 3


@dataclass
class LookupStats:
    lookup_id: str
    target: bytes
    iterations: int = 0
    rpc_count: int = 0
    timeouts: int = 0
    result: List[Contact] = field(default_factory=list)
    trace: List[List[bytes]] = field(default_factory=list)


async def iterative_find_node(
        local_id: bytes,
        target: bytes,
        initial_contacts: List[Contact],
        rpc_find_node: Callable[[Contact, bytes], Awaitable[List[Contact]]],
        k: int = 3
) -> LookupStats:
    stats = LookupStats(lookup_id=uuid.uuid4().hex[:8], target=target)

    # Инициализация: сортируем известные контакты по удаленности от цели
    shortlist = sorted(
        (contact for contact in initial_contacts if contact.node_id != local_id),
        key=lambda c: distance_int(c.node_id, target),
    )
    queried = set()

    if any(c.node_id == target for c in shortlist):
        stats.result = [c for c in shortlist if c.node_id == target]
        return stats

    while True:
        stats.iterations += 1

        # Выбираем до ALPHA ближайших неопрошенных узлов
        to_query = [c for c in shortlist if c.node_id not in queried][:ALPHA]
        if not to_query:
            break

        stats.trace.append([c.node_id for c in to_query])
        stats.rpc_count += len(to_query)

        # Параллельные запросы
        tasks = [rpc_find_node(c, target) for c in to_query]
        for c in to_query:
            queried.add(c.node_id)

        responses = await asyncio.gather(*tasks, return_exceptions=True)

        new_contacts = []
        for resp in responses:
            if isinstance(resp, Exception):
                stats.timeouts += 1
                continue
            new_contacts.extend(resp)

        # Обновляем список кандидатов
        for nc in new_contacts:
            if nc.node_id != local_id and nc.node_id not in queried and nc.node_id not in [c.node_id for c in shortlist]:
                shortlist.append(nc)

        # Сортируем и оставляем только k ближайших
        shortlist.sort(key=lambda c: distance_int(c.node_id, target))
        shortlist = shortlist[:k]

        # Условие выхода: опросили всех в текущем shortlist
        if all(c.node_id in queried for c in shortlist):
            break

    stats.result = shortlist[:k]
    return stats
