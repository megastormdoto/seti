import tempfile
from pathlib import Path
from src.identity.keys import (generate_identity, load_identity, node_id,
                               public_key_bytes, canonical_encode_public_key)

def test_node_id_deterministic():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "key.ed25519"
        k1 = generate_identity(p)
        k2 = load_identity(p)
        assert node_id(k1) == node_id(k2)

def test_node_id_is_32_bytes():
    with tempfile.TemporaryDirectory() as d:
        k = generate_identity(Path(d) / "key.ed25519")
        assert len(node_id(k)) == 32

def test_canonical_encode_stable():
    with tempfile.TemporaryDirectory() as d:
        k = generate_identity(Path(d) / "key.ed25519")
        pub = public_key_bytes(k)
        assert canonical_encode_public_key(pub) == canonical_encode_public_key(pub)

def test_private_key_not_in_repo():
    # ключ пишется в указанный каталог, а не в src/
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "key.ed25519"
        generate_identity(p)
        assert p.exists()
        assert p.read_bytes()  # 32 байта raw
        assert len(p.read_bytes()) == 32