"""Loopback HTTPS fixture shared by unit tests and the frozen binary check."""

import datetime
import http.server
import ipaddress
import os
import ssl
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _certificate(subject, issuer, public_key, signing_key, extensions):
    now = datetime.datetime.now(datetime.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
    )
    for extension, critical in extensions:
        builder = builder.add_extension(extension, critical=critical)
    return builder.sign(signing_key, hashes.SHA256())


def _write_tls_files(directory):
    """Write a test CA bundle and a server certificate chain for 127.0.0.1."""
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CLI Test CA")])
    ca_cert = _certificate(
        ca_name,
        ca_name,
        ca_key.public_key(),
        ca_key,
        [
            (x509.BasicConstraints(ca=True, path_length=None), True),
            (
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                True,
            ),
            (x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False),
        ],
    )
    server_key = ec.generate_private_key(ec.SECP256R1())
    server_cert = _certificate(
        x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]),
        ca_name,
        server_key.public_key(),
        ca_key,
        [
            (x509.BasicConstraints(ca=False, path_length=None), True),
            (
                x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
                ),
                False,
            ),
            (x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False),
            (
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                False,
            ),
        ],
    )
    ca_bundle = directory / "ca.pem"
    ca_bundle.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    chain = directory / "server.pem"
    chain.write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + server_cert.public_bytes(serialization.Encoding.PEM)
    )
    return ca_bundle, chain


class _OkHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        body = b'{"detail": "local TLS test", "version": "1.0.0"}'
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _QuietHTTPServer(http.server.HTTPServer):
    def handle_error(self, request, client_address):
        pass


@contextmanager
def serve_https(tmp_path):
    """Serve HTTPS on 127.0.0.1 with a certificate from a test CA."""
    ca_bundle, chain = _write_tls_files(tmp_path)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.minimum_version = ssl.TLSVersion.TLSv1_2
    server_context.load_cert_chain(chain)
    server = _QuietHTTPServer(("127.0.0.1", 0), _OkHandler)
    server.socket = server_context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"https://127.0.0.1:{server.server_port}/", ca_bundle
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def check_binary(binary, directory):
    """Test the CLI against two private CAs without modifying any OS roots."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("CLOUDSMITH_", "SSL_CERT_"))
    }
    env.update(CLOUDSMITH_NO_TELEMETRY="1", NO_PROXY="127.0.0.1")
    other = directory / "other"
    other.mkdir()
    unrelated, _ = _write_tls_files(other)
    with serve_https(directory) as (url, ca_bundle):
        command = [
            binary,
            "check",
            "service",
            "--api-host",
            url,
            "--ssl-system-trust-store",
            "-F",
            "json",
        ]

        def check(bundle, *, trusted):
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=30,
                env={**env, "REQUESTS_CA_BUNDLE": str(bundle)},
            )
            output = result.stdout + result.stderr
            if trusted:
                if result.returncode or "local TLS test" not in result.stdout:
                    raise RuntimeError(f"Trusted certificate rejected: {output}")
            elif not result.returncode or "The TLS certificate" not in output:
                raise RuntimeError(
                    f"Expected certificate verification failure: {output}"
                )

        check(unrelated, trusted=False)
        check(ca_bundle, trusted=True)
        if sys.platform.startswith("linux"):
            # OpenSSL takes its default trust file from SSL_CERT_FILE.
            # The Requests bundle still contains only the unrelated CA.
            env["SSL_CERT_FILE"] = str(ca_bundle)
            check(unrelated, trusted=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check_binary(sys.argv[1], Path(tmp))
