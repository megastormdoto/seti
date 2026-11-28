from dataclasses import dataclass
from typing import List, Optional

@dataclass
class Contact:
    node_id: bytes
    host: str
    port: int
    last_seen: float = 0.0
    failures: int = 0

    def key(self) -> bytes:
        return self.node_id

class KBucket:
    """Один k-bucket. Контакты от LRU (index 0) к MRU (index -1)."""
    def __init__(self, capacity: int):
        self.capacity = capacity
        self._contacts: List[Contact] = []

    def __len__(self) -> int:
        return len(self._contacts)

    def contacts(self) -> List[Contact]:
        return list(self._contacts)

    def get(self, node_id: bytes) -> Optional[Contact]:
        for c in self._contacts:
            if c.node_id == node_id:
                return c
        return None

    def touch(self, contact: Contact) -> None:
        existing = self.get(contact.node_id)
        if existing:
            self._contacts.remove(existing)
            existing.last_seen = contact.last_seen
            existing.host = contact.host
            existing.port = contact.port
            existing.failures = 0
            self._contacts.append(existing)

    def add(self, contact: Contact) -> Optional[Contact]:
        """Возвращает LRU-контакт, если bucket полон, иначе None."""
        existing = self.get(contact.node_id)
        if existing is not None:
            self.touch(contact)
            return None
        if len(self._contacts) < self.capacity:
            self._contacts.append(contact)
            return None
        return self._contacts[0]

    def replace_oldest(self, contact: Contact) -> None:
        if self._contacts:
            self._contacts.pop(0)
        self._contacts.append(contact)

    def keep_oldest(self) -> None:
        if self._contacts:
            self._contacts.append(self._contacts.pop(0))