import pytest
from src.dht.xor import xor_distance, distance_int, common_prefix_len, bucket_index
from src.dht.kbucket import KBucket, Contact
from src.dht.routing import RoutingTable
from src.dht.lookup import iterative_find_node


def rid(b: int = 0) -> bytes:
    return bytes([b]) * 32


# --- Тесты XOR ---
def test_xor_metric():
    a, b = rid(0x01), rid(0x02)
    assert xor_distance(a, a) == b"\x00" * 32
    assert xor_distance(a, b) == xor_distance(b, a)


def test_common_prefix_len():
    a = bytes([0b00000000]) + b"\x00" * 31
    b = bytes([0b00000001]) + b"\x00" * 31
    assert common_prefix_len(a, b) == 7
    assert bucket_index(a, b) == 7


# --- Тесты KBucket ---
def test_kbucket_lru_and_eviction():
    kb = KBucket(capacity=2)
    c1 = Contact(rid(1), "h1", 1)
    c2 = Contact(rid(2), "h2", 2)
    kb.add(c1)
    kb.add(c2)

    # Третий контакт вытесняет первый (LRU)
    c3 = Contact(rid(3), "h3", 3)
    evict = kb.add(c3)
    assert evict.node_id == c1.node_id

    # PING к c1 успешен -> c3 не добавляется, c1 остается
    kb.keep_oldest()
    assert kb.get(c1.node_id) is not None
    assert kb.get(c3.node_id) is None


# --- Интеграционный тест итеративного поиска (E2-6) ---
class MockNode:
    def __init__(self, node_id: bytes):
        self.node_id = node_id
        self.contact = Contact(node_id, "127.0.0.1", 0)
        self.routing = RoutingTable(node_id, k=3)

    async def rpc_find_node(self, target: bytes) -> list[Contact]:
        # Возвращаем k ближайших из своей таблицы
        closest = self.routing.closest(target, n=3)
        # Если мы сами ближе, добавляем себя
        if not closest or distance_int(self.node_id, target) < distance_int(closest[-1].node_id, target):
            closest.append(self.contact)
        return closest[:3]


@pytest.mark.asyncio
async def test_multihop_lookup():
    node_a = MockNode(b"\x00" * 32)
    node_b = MockNode(b"\x00" * 31 + b"\x01")
    node_c = MockNode(b"\x00" * 31 + b"\x02")

    # A знает только B
    node_a.routing.add(node_b.contact)
    # B знает C
    node_b.routing.add(node_c.contact)

    target = node_c.node_id

    # Имитация RPC: запросы идут к нужному MockNode
    async def fake_rpc(contact: Contact, target: bytes):
        if contact.node_id == node_b.node_id:
            return await node_b.rpc_find_node(target)
        if contact.node_id == node_c.node_id:
            return await node_c.rpc_find_node(target)
        return []

    stats = await iterative_find_node(
        local_id=node_a.node_id,
        target=target,
        initial_contacts=[node_b.contact],
        rpc_find_node=fake_rpc
    )

    # A должен найти C через B
    found_ids = [c.node_id for c in stats.result]
    assert node_c.node_id in found_ids