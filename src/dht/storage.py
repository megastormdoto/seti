import time
from typing import Dict, Optional, Tuple

from src.dht.record import NodeRecord


class RecordStorage:
    """Локальное хранилище подписанных DHT-записей.

    Ключ — record_key() (SHA-256("node:" || NodeID)).
    Для каждого ключа хранится одна валидная запись с максимальным
    sequence_number. Откат (меньший sequence_number) отклоняется.
    """

    def __init__(self, ttl_max: float = 300.0):
        self.ttl_max = ttl_max
        self._store: Dict[bytes, NodeRecord] = {}

    def __len__(self) -> int:
        return len(self._store)

    def get(self, key: bytes, now: Optional[float] = None) -> Optional[NodeRecord]:
        now = now if now is not None else time.time()
        rec = self._store.get(key)
        if rec is None:
            return None
        if rec.is_expired(now):
            del self._store[key]
            return None
        return rec

    def put(self, rec: NodeRecord, now: Optional[float] = None) -> Tuple[bool, str]:
        """Возвращает (ok, reason)."""
        now = now if now is not None else time.time()

        if not rec.is_valid(now):
            return False, "invalid_record"

        if rec.expires_at - now > self.ttl_max:
            return False, "ttl_too_long"

        key = rec.record_key()
        existing = self._store.get(key)

        if existing is not None:
            if rec.sequence_number < existing.sequence_number:
                return False, "rollback"
            if rec.sequence_number == existing.sequence_number:
                # идемпотентный повтор — не ошибка, но и не обновление
                return True, "duplicate"
            self._store[key] = rec
            return True, "updated"

        self._store[key] = rec
        return True, "stored"

    def purge_expired(self, now: Optional[float] = None) -> int:
        now = now if now is not None else time.time()
        dead = [k for k, r in self._store.items() if r.is_expired(now)]
        for k in dead:
            del self._store[k]
        return len(dead)

    def keys(self):
        return list(self._store.keys())