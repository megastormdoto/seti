from src.security.e2e import (
    generate_x25519_keypair, derive_shared_key,
    encrypt_message, decrypt_message,
)


def test_e2e_roundtrip():
    a_priv, a_pub = generate_x25519_keypair()
    b_priv, b_pub = generate_x25519_keypair()

    key_a = derive_shared_key(a_priv, b_pub)
    key_b = derive_shared_key(b_priv, a_pub)
    assert key_a == key_b  # одинаковый общий секрет

    ct = encrypt_message(key_a, b"hello world")
    pt = decrypt_message(key_b, ct)
    assert pt == b"hello world"


def test_e2e_wrong_key_fails():
    a_priv, a_pub = generate_x25519_keypair()
    b_priv, b_pub = generate_x25519_keypair()
    c_priv, c_pub = generate_x25519_keypair()

    key_ab = derive_shared_key(a_priv, b_pub)
    key_ac = derive_shared_key(a_priv, c_pub)

    ct = encrypt_message(key_ab, b"secret")
    try:
        decrypt_message(key_ac, ct)
        assert False, "should have raised"
    except Exception:
        pass