import ssl
import hashlib
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.x509.oid import NameOID

from src.identity.keys import canonical_encode_public_key


def peer_node_id(writer) -> bytes:
    tls = writer.get_extra_info("ssl_object")
    certificate = tls.getpeercert(binary_form=True) if tls else None
    if not certificate:
        raise ValueError("Missing peer TLS certificate")
    cert = x509.load_der_x509_certificate(certificate)
    public_key = cert.public_key()
    if not isinstance(public_key, Ed25519PublicKey):
        raise ValueError("Expected an Ed25519 identity key")
    expected = hashlib.sha256(
        canonical_encode_public_key(public_key.public_bytes_raw())
    ).digest()
    names = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    if len(names) != 1 or names[0].value != expected.hex():
        raise ValueError("Certificate NodeID does not match its public key")
    return expected


def create_server_context(cert_path: Path, key_path: Path, client_cert_path: Path) -> ssl.SSLContext:
    """Сервер: требует сертификат клиента и доверяет ему."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)

    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.maximum_version = ssl.TLSVersion.TLSv1_3

    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

    # Доверяем сертификату клиента (самоподписанному)
    ctx.load_verify_locations(cafile=str(client_cert_path))
    ctx.verify_mode = ssl.CERT_REQUIRED

    ctx.options |= ssl.OP_NO_TICKET

    return ctx


def create_client_context(cert_path: Path, key_path: Path, server_cert_path: Path) -> ssl.SSLContext:
    """Клиент: требует сертификат сервера и доверяет ему."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.maximum_version = ssl.TLSVersion.TLSv1_3

    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

    # Доверяем сертификату сервера (самоподписанному)
    ctx.load_verify_locations(cafile=str(server_cert_path))
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED

    ctx.options |= ssl.OP_NO_TICKET

    return ctx
