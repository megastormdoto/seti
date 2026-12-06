import time
from typing import Set, Dict
from dataclasses import dataclass, field


@dataclass
class ReplayWindow:
    """Защита от replay в рамках одной сессии."""
    seen_ids: Set[bytes] = field(default_factory=set)
    window_seconds: float = 300.0
    _timestamps: Dict[bytes, float] = field(default_factory=dict)

    def check_and_add(self, request_id: bytes) -> bool:
        """Возвращает True, если ID новый (можно обрабатывать), False — если повтор."""
        now = time.time()
        # Чистим старые записи
        expired = [rid for rid, ts in self._timestamps.items() if now - ts > self.window_seconds]
        for rid in expired:
            self._timestamps.pop(rid, None)
            self.seen_ids.discard(rid)

        if request_id in self.seen_ids:
            return False
        self.seen_ids.add(request_id)
        self._timestamps[request_id] = now
        return True