import os
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey, X25519PublicKey,
)
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def generate_x25519_keypair():
    priv = X25519PrivateKey.generate()
    pub = priv.public_key()
    return (
        priv,
        pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw),
    )


def derive_shared_key(priv: X25519PrivateKey, peer_pub_bytes: bytes) -> bytes:
    peer_pub = X25519PublicKey.from_public_bytes(peer_pub_bytes)
    shared = priv.exchange(peer_pub)
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"p2p-e2e-v1",
        info=b"app-message",
    )
    return hkdf.derive(shared)


def encrypt_message(shared_key: bytes, plaintext: bytes) -> bytes:
    aes = AESGCM(shared_key)
    nonce = os.urandom(12)
    ct = aes.encrypt(nonce, plaintext, None)
    return nonce + ct


def decrypt_message(shared_key: bytes, blob: bytes) -> bytes:
    aes = AESGCM(shared_key)
    nonce, ct = blob[:12], blob[12:]
    return aes.decrypt(nonce, ct, None)