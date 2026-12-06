import hashlib
import time
from dataclasses import dataclass
from typing import List, Optional

import cbor2
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)


def _canonical(obj: dict) -> bytes:
    return cbor2.dumps(obj, canonical=True)


@dataclass
class NodeRecord:
    node_id: bytes
    identity_public_key: bytes
    addresses: List[str]
    sequence_number: int
    issued_at: float
    expires_at: float
    encryption_public_key: bytes = b""
    signature: bytes = b""

    def unsigned_dict(self) -> dict:
        return {
            "node_id": self.node_id,
            "identity_public_key": self.identity_public_key,
            "addresses": list(self.addresses),
            "sequence_number": self.sequence_number,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "encryption_public_key": self.encryption_public_key,
        }

    def to_bytes(self) -> bytes:
        d = self.unsigned_dict()
        d["signature"] = self.signature
        return _canonical(d)

    @classmethod
    def from_bytes(cls, raw: bytes) -> "NodeRecord":
        d = cbor2.loads(raw)
        return cls(
            node_id=bytes(d["node_id"]),
            identity_public_key=bytes(d["identity_public_key"]),
            addresses=list(d["addresses"]),
            sequence_number=int(d["sequence_number"]),
            issued_at=float(d["issued_at"]),
            expires_at=float(d["expires_at"]),
            encryption_public_key=bytes(d.get("encryption_public_key", b"")),
            signature=bytes(d["signature"]),
        )

    def sign(self, private_key: Ed25519PrivateKey) -> None:
        self.signature = private_key.sign(_canonical(self.unsigned_dict()))

    def verify_signature(self) -> bool:
        try:
            pub = Ed25519PublicKey.from_public_bytes(self.identity_public_key)
            pub.verify(self.signature, _canonical(self.unsigned_dict()))
            return True
        except (InvalidSignature, ValueError):
            return False

    def verify_node_id(self) -> bool:
        expected = hashlib.sha256(
            _canonical({"pk": self.identity_public_key, "alg": "Ed25519"})
        ).digest()
        return expected == self.node_id

    def is_expired(self, now: Optional[float] = None) -> bool:
        now = now if now is not None else time.time()
        return now >= self.expires_at

    def is_valid(self, now: Optional[float] = None) -> bool:
        return (
            self.verify_node_id()
            and self.verify_signature()
            and not self.is_expired(now)
            and len(self.node_id) == 32
            and len(self.identity_public_key) == 32
            and len(self.signature) == 64
            and self.sequence_number >= 0
            and len(self.addresses) > 0
        )

    def record_key(self) -> bytes:
        return hashlib.sha256(b"node:" + self.node_id).digest()


def make_record(private_key: Ed25519PrivateKey,
                addresses: List[str],
                sequence_number: int,
                ttl: float = 180.0,
                encryption_public_key: bytes = b"") -> NodeRecord:
    from src.identity.keys import public_key_bytes, node_id
    now = time.time()
    rec = NodeRecord(
        node_id=node_id(private_key),
        identity_public_key=public_key_bytes(private_key),
        addresses=list(addresses),
        sequence_number=sequence_number,
        issued_at=now,
        expires_at=now + ttl,
        encryption_public_key=encryption_public_key,
    )
    rec.sign(private_key)
    return rec