from typing import List, Optional
from src.dht.kbucket import Contact, KBucket
from src.dht.xor import bucket_index, distance_int

class RoutingTable:
    def __init__(self, local_id: bytes, k: int):
        self.local_id = local_id
        self.k = k
        self.buckets = [KBucket(k) for _ in range(256)]

    def bucket_for(self, node_id: bytes) -> KBucket:
        return self.buckets[bucket_index(self.local_id, node_id)]

    def add(self, contact: Contact) -> Optional[Contact]:
        if contact.node_id == self.local_id:
            return None
        return self.bucket_for(contact.node_id).add(contact)

    def contains(self, node_id: bytes) -> bool:
        return self.bucket_for(node_id).get(node_id) is not None

    def closest(self, target: bytes, n: int) -> List[Contact]:
        all_contacts = []
        for b in self.buckets:
            all_contacts.extend(b.contacts())
        all_contacts.sort(key=lambda c: distance_int(c.node_id, target))
        return all_contacts[:n]

    def total_contacts(self) -> int:
        return sum(len(b) for b in self.buckets)