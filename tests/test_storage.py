import time
from src.identity.keys import generate_identity
from src.dht.record import make_record
from src.dht.storage import RecordStorage


def _key(tmp_path, name="k.ed25519"):
    return generate_identity(tmp_path / name)


def test_put_and_get(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1)
    st = RecordStorage()
    ok, reason = st.put(rec)
    assert ok and reason == "stored"
    assert st.get(rec.record_key()) is rec


def test_duplicate_sequence(tmp_path):
    key = _key(tmp_path)
    rec1 = make_record(key, ["127.0.0.1:7000"], sequence_number=1)
    rec2 = make_record(key, ["127.0.0.1:7001"], sequence_number=1)
    st = RecordStorage()
    st.put(rec1)
    ok, reason = st.put(rec2)
    assert ok and reason == "duplicate"
    assert st.get(rec1.record_key()) is rec1  # старая не заменена


def test_rollback_rejected(tmp_path):
    key = _key(tmp_path)
    rec1 = make_record(key, ["127.0.0.1:7000"], sequence_number=2)
    rec0 = make_record(key, ["127.0.0.1:7000"], sequence_number=1)
    st = RecordStorage()
    st.put(rec1)
    ok, reason = st.put(rec0)
    assert not ok and reason == "rollback"
    assert st.get(rec1.record_key()) is rec1


def test_update_with_higher_sequence(tmp_path):
    key = _key(tmp_path)
    rec1 = make_record(key, ["127.0.0.1:7000"], sequence_number=1)
    rec2 = make_record(key, ["127.0.0.1:7002"], sequence_number=2)
    st = RecordStorage()
    st.put(rec1)
    ok, reason = st.put(rec2)
    assert ok and reason == "updated"
    assert st.get(rec2.record_key()) is rec2


def test_expired_get_returns_none(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1, ttl=0.0)
    st = RecordStorage()
    st.put(rec)
    assert st.get(rec.record_key()) is None


def test_invalid_signature_rejected(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1)
    rec.addresses = ["evil:6666"]
    st = RecordStorage()
    ok, reason = st.put(rec)
    assert not ok and reason == "invalid_record"


def test_ttl_too_long_rejected(tmp_path):
    key = _key(tmp_path)
    rec = make_record(key, ["127.0.0.1:7000"], sequence_number=1, ttl=10_000)
    st = RecordStorage(ttl_max=300)
    ok, reason = st.put(rec)
    assert not ok and reason == "ttl_too_long"