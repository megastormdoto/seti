import ssl
from pathlib import Path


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