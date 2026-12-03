"""Generate a local CA and HTTPS certificate for live phone camera scanning.

Browsers only expose getUserMedia (the live camera preview) on secure origins.
This script creates:

    certs/local-ca.crt   root certificate to install on the phone (one time)
    certs/local-ca.key   root private key (never share or commit)
    certs/server.crt     HTTPS certificate for this PC's LAN IP addresses
    certs/server.key     HTTPS private key (never share or commit)

Run it again whenever the PC's LAN IP changes; the phone keeps trusting the
same root CA, so it does not need to reinstall anything.
"""
import os
import socket
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address, ip_network
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT = Path(__file__).resolve().parents[2]
CERT_DIR = ROOT / "certs"
CA_CERT = CERT_DIR / "local-ca.crt"
CA_KEY = CERT_DIR / "local-ca.key"
SERVER_CERT = CERT_DIR / "server.crt"
SERVER_KEY = CERT_DIR / "server.key"

CA_VALID_DAYS = 3650
SERVER_VALID_DAYS = 397  # iOS rejects TLS certificates valid for more than 825 days.


def _write_key(path: Path, key) -> None:
    path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _local_ips() -> list:
    """Return the LAN IPv4 addresses this PC can be reached on."""
    values = {"127.0.0.1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            values.add(info[4][0])
    except OSError:
        pass

    extra = os.environ.get("LOCAL_HTTPS_IPS", "")
    values.update(part.strip() for part in extra.split(",") if part.strip())

    addresses = []
    for value in values:
        try:
            address = ip_address(value)
        except ValueError:
            continue
        if address.version != 4 or address.is_unspecified or address.is_multicast:
            continue
        if address in ip_network("169.254.0.0/16"):
            continue
        addresses.append(address)
    return sorted(set(addresses), key=lambda address: address.packed)


def _load_or_create_ca():
    if CA_CERT.is_file() and CA_KEY.is_file():
        certificate = x509.load_pem_x509_certificate(CA_CERT.read_bytes())
        key = serialization.load_pem_private_key(CA_KEY.read_bytes(), password=None)
        return certificate, key

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "House Management"),
            x509.NameAttribute(NameOID.COMMON_NAME, "House Management Local CA"),
        ]
    )
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=CA_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )

    CERT_DIR.mkdir(parents=True, exist_ok=True)
    CA_CERT.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    _write_key(CA_KEY, key)
    return certificate, key


def _create_server_certificate(ca_certificate, ca_key, addresses: list):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    common_name = x509.NameAttribute(NameOID.COMMON_NAME, "House Management POS")
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "House Management"),
            common_name,
        ]
    )

    hostname = socket.gethostname().strip()
    names = [x509.DNSName("localhost")]
    if hostname and "." not in hostname and hostname.lower() != "localhost":
        names.append(x509.DNSName(hostname))
    names.extend(x509.IPAddress(address) for address in addresses)

    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_certificate.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=SERVER_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    SERVER_CERT.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    _write_key(SERVER_KEY, key)
    return certificate


def main() -> None:
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    addresses = _local_ips()
    ca_certificate, ca_key = _load_or_create_ca()
    certificate = _create_server_certificate(ca_certificate, ca_key, addresses)

    print("Local HTTPS certificate ready.")
    print(f"  CA certificate (install on the phone): {CA_CERT}")
    print(f"  Server certificate: {SERVER_CERT}")
    print(f"  Server key: {SERVER_KEY}")
    print("HTTPS addresses:")
    print("  https://localhost:8443")
    for address in addresses:
        if not address.is_loopback:
            print(f"  https://{address}:8443")
    print("")
    print("Phone setup (one time):")
    print("  1. Open http://<LAN-IP>:8000/ca.crt on the phone and install the profile.")
    print("  2. Trust the CA in the phone's certificate settings.")
    print("  3. Open the HTTPS address above, log in, and use Manager scan.")
    print("")
    print(f"Certificate valid until {certificate.not_valid_after_utc.date().isoformat()}")


if __name__ == "__main__":
    main()
