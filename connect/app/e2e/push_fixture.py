"""LABELLED LOCAL push-service fixture for the M54.S01.T001 CONNECT push e2e (stands in for the browser vendor's push service; nothing
leaves this machine). Makes a throwaway TLS certificate for 127.0.0.1 and a browser-like P-256 key pair, serves HTTPS on 127.0.0.1:<port>,
decrypts every push (RFC 8291) and appends the plaintext JSON to <dir>/received.jsonl.

Usage: python push_fixture.py <dir> [port]   writes <dir>/cert.pem (trust it in the ERP process: SSL_CERT_FILE) and <dir>/keys.json
"""
import datetime
import http.server
import ipaddress
import json
import os
import ssl
import struct
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.x509.oid import NameOID
import base64

out, port = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 18443
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()   # noqa: E731
unb64 = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))   # noqa: E731

tls_key = ec.generate_private_key(ec.SECP256R1())
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "povu push fixture")])
now = datetime.datetime.now(datetime.timezone.utc)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(tls_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(hours=2))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(tls_key, hashes.SHA256()))
with open(os.path.join(out, "cert.pem"), "wb") as f:
    f.write(cert.public_bytes(serialization.Encoding.PEM))
with open(os.path.join(out, "tls_key.pem"), "wb") as f:
    f.write(tls_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))

ua = ec.generate_private_key(ec.SECP256R1())
ua_pub = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
auth = os.urandom(16)
with open(os.path.join(out, "keys.json"), "w") as f:
    json.dump({"endpoint": f"https://127.0.0.1:{port}/povu-connect-e2e", "keys": {"p256dh": b64(ua_pub), "auth": b64(auth)}}, f)


def decrypt(body: bytes) -> bytes:
    salt, idlen = body[:16], body[20]
    as_pub, ct = body[21:21 + idlen], body[21 + idlen:]
    shared = ua.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    hk = lambda s, i, k, n: HKDF(algorithm=hashes.SHA256(), length=n, salt=s, info=i).derive(k)   # noqa: E731
    ikm = hk(auth, b"WebPush: info\x00" + ua_pub + as_pub, shared, 32)
    plain = AESGCM(hk(salt, b"Content-Encoding: aes128gcm\x00", ikm, 16)).decrypt(hk(salt, b"Content-Encoding: nonce\x00", ikm, 12), ct, None)
    return plain[:-1]


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        rec = {"urgency": self.headers.get("Urgency"), "vapid": self.headers.get("Authorization", "").startswith("vapid t="),
               "payload": json.loads(decrypt(body))}
        with open(os.path.join(out, "received.jsonl"), "a") as f:
            f.write(json.dumps(rec) + "\n")
        self.send_response(201)
        self.end_headers()

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", port), H)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(os.path.join(out, "cert.pem"), os.path.join(out, "tls_key.pem"))
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
print("push fixture ready", flush=True)
srv.serve_forever()
