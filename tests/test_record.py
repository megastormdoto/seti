import time
from src.identity.keys import generate_identity
from src.dht.record import NodeRecord, make_record


def _key(tmp_path, name="k.ed25519"):
    return generate_identity(tmp_path / name)


def test_sign_and_verify_ok(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1)
    assert rec.verify_node_id()
    assert rec.verify_signature()
    assert rec.is_valid()


def test_tampered_field_rejected(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1)
    rec.addresses = ["evil:6666"]
    assert not rec.verify_signature()


def test_expired_rejected(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1, ttl=0.0)
    assert rec.is_expired()


def test_wrong_node_id_rejected(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1)
    rec.node_id = b"\x00" * 32
    assert not rec.verify_node_id()


def test_roundtrip_bytes(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=7)
    raw = rec.to_bytes()
    rec2 = NodeRecord.from_bytes(raw)
    assert rec2.node_id == rec.node_id
    assert rec2.sequence_number == 7
    assert rec2.verify_signature()