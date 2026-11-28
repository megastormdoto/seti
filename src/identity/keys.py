import hashlib
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
import cbor2

def generate_identity(path: Path) -> Ed25519PrivateKey:
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    path.write_bytes(raw)
    path.chmod(0o600)
    return key

def load_identity(path: Path) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(path.read_bytes())

def public_key_bytes(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )

def canonical_encode_public_key(pub: bytes) -> bytes:
    return cbor2.dumps({"pk": pub, "alg": "Ed25519"}, canonical=True)

def node_id(key: Ed25519PrivateKey) -> bytes:
    pub = public_key_bytes(key)
    return hashlib.sha256(canonical_encode_public_key(pub)).digest()