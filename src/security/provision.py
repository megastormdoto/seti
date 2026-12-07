import argparse
from pathlib import Path

from src.identity.keys import generate_identity, load_identity, node_id
from src.security.certs import generate_self_signed_cert


def prepare_identity(state: Path):
    identity_path = state / "node_key.ed25519"
    key = load_identity(identity_path) if identity_path.exists() else generate_identity(identity_path)
    certificate = state / "node.pem"
    tls_key = state / "node_tls_key.pem"
    if not certificate.exists() or not tls_key.exists():
        generate_self_signed_cert(key, node_id(key), certificate, tls_key)
    return key, certificate, tls_key


def main():
    parser = argparse.ArgumentParser(description="Provision identities and a public TLS trust bundle for the local test network.")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("states", type=Path, nargs="+")
    args = parser.parse_args()
    certificates = []
    for state in args.states:
        _, certificate, _ = prepare_identity(state)
        certificates.append(certificate.read_bytes().strip())
    temporary = args.bundle.with_suffix(".tmp")
    temporary.write_bytes(b"\n".join(certificates) + b"\n")
    temporary.replace(args.bundle)


if __name__ == "__main__":
    main()
