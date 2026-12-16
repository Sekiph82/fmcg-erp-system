"""M60.G4b real SFTP transport against a real OpenSSH SFTP server (atmoz/sftp container bound to 127.0.0.1 only).

Opt in with SFTP_TEST_DOCKER=1 (needs Docker and the atmoz/sftp image). The fixture starts a uniquely named container, runs the
tests, then stops and removes it with its volumes. Synthetic POVU files only; no real server, no real credentials."""
import asyncio
import base64
import hashlib
import os
import socket
import subprocess
import threading
import time
import uuid

import pytest

if os.environ.get("SFTP_TEST_DOCKER") != "1":
    pytest.skip("set SFTP_TEST_DOCKER=1 to run against the local atmoz/sftp container", allow_module_level=True)
paramiko = pytest.importorskip("paramiko")

from app.services import m60_sync_channels as ch  # noqa: E402

USER, PW = "povuacc", "pw-" + uuid.uuid4().hex[:10]
NAME = "m60g4b-sftp-" + uuid.uuid4().hex[:8]


def _docker(*a, check=True):
    return subprocess.run(["docker", *a], capture_output=True, text=True, timeout=120, check=check)


def _fingerprint(host, port) -> str:
    s = socket.create_connection((host, port), timeout=10)
    tr = paramiko.Transport(s)
    try:
        tr.start_client(timeout=10)
        return "SHA256:" + base64.b64encode(hashlib.sha256(tr.get_remote_server_key().asbytes()).digest()).decode().rstrip("=")
    finally:
        tr.close()


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    _docker("run", "-d", "--name", NAME, "-p", f"127.0.0.1:{port}:22", "atmoz/sftp", f"{USER}:{PW}:::upload")
    try:
        for _ in range(60):
            try:
                fp = _fingerprint("127.0.0.1", port)
                break
            except Exception:
                time.sleep(1)
        else:
            pytest.fail("the SFTP container did not come up: " + _docker("logs", NAME, check=False).stdout[-500:])
        priv = Ed25519PrivateKey.generate()
        pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()).decode()
        pub = priv.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
        d = tmp_path_factory.mktemp("sftpkey")
        (d / "k.pub").write_text(pub + "\n")
        _docker("cp", str(d / "k.pub"), f"{NAME}:/tmp/k.pub")
        _docker("exec", NAME, "sh", "-c", f"mkdir -p /home/{USER}/.ssh && cat /tmp/k.pub > /home/{USER}/.ssh/authorized_keys && "
                f"chown -R {USER} /home/{USER}/.ssh && chmod 700 /home/{USER}/.ssh && chmod 600 /home/{USER}/.ssh/authorized_keys")
        yield {"host": "127.0.0.1", "port": port, "fp": fp, "key": pem}
    finally:
        _docker("rm", "-f", "-v", NAME, check=False)


def cfg(server, **kw):
    return {"host": server["host"], "port": server["port"], "username": USER, "remote_dir": "/upload", "host_key_sha256": server["fp"], **kw}


def admin(server):
    """A second, independent SFTP client to look at what the server really holds."""
    c = paramiko.Transport((server["host"], server["port"]))
    c.connect(username=USER, password=PW)
    return c, paramiko.SFTPClient.from_transport(c)


def names(server, d="/upload"):
    t, s = admin(server)
    try:
        return sorted(s.listdir(d))
    finally:
        s.close()
        t.close()


def test_password_login_with_pinned_key_and_ping(server):
    out = asyncio.run(ch.SftpChannel(cfg(server), {"password": PW}).ping())
    assert out.endswith("in /upload")


def test_inbound_files_are_fetched_oldest_first_and_moved_to_processed_or_failed(server):
    t, s = admin(server)
    try:
        for n, body in (("in_a.csv", b"sku,qty\nPOVU-ALC-1L,5\n"), ("in_b.csv", b"sku,qty\nPOVU-ALC-1L,7\n"), ("note.txt", b"x"), ("half.csv.part", b"x")):
            with s.open(f"/upload/{n}", "wb") as f:
                f.write(body)
            time.sleep(1.1)                                           # distinct mtimes: oldest first
    finally:
        s.close()
        t.close()
    sf = ch.SftpChannel(cfg(server), {"password": PW})
    files = asyncio.run(sf.fetch("*.csv"))
    assert [n for n, _ in files] == ["in_a.csv", "in_b.csv"] and files[0][1].startswith(b"sku,qty")
    asyncio.run(sf.finish("in_a.csv", True))
    asyncio.run(sf.finish("in_b.csv", False))
    top = names(server)
    assert "in_a.csv" not in top and "in_b.csv" not in top and "note.txt" in top and "half.csv.part" in top
    assert [n for n in names(server, "/upload/processed") if n.endswith("-in_a.csv")] and [n for n in names(server, "/upload/failed") if n.endswith("-in_b.csv")]
    assert asyncio.run(sf.fetch("*.csv")) == []                       # nothing left to process twice


def test_outbound_file_is_uploaded_atomically_and_can_be_replaced(server):
    sf = ch.SftpChannel(cfg(server), {"password": PW})
    assert asyncio.run(sf.put("povu_out.csv", b"v1\n")) == "/upload/povu_out.csv"
    assert "povu_out.csv" in names(server) and "povu_out.csv.part" not in names(server)
    asyncio.run(sf.put("povu_out.csv", b"v2-longer\n"))              # the same name again replaces it, no .part left behind
    t, s = admin(server)
    try:
        with s.open("/upload/povu_out.csv", "rb") as f:
            assert f.read() == b"v2-longer\n"
    finally:
        s.close()
        t.close()
    assert "povu_out.csv.part" not in names(server)


def test_wrong_host_key_is_refused_before_any_credential_is_sent(server):
    bad = "SHA256:" + base64.b64encode(hashlib.sha256(b"not the server").digest()).decode().rstrip("=")
    with pytest.raises(ch.ChannelError) as e:
        asyncio.run(ch.SftpChannel(cfg(server, host_key_sha256=bad), {"password": PW}).ping())
    assert e.value.status == 403 and e.value.code == "HOST_KEY_MISMATCH" and "host key" in str(e.value)
    assert PW not in str(e.value)


def test_bad_password_and_unknown_user_are_auth_failed(server):
    with pytest.raises(ch.ChannelError) as e:
        asyncio.run(ch.SftpChannel(cfg(server), {"password": "wrong"}).ping())
    assert e.value.status == 401 and e.value.code == "AUTH_FAILED" and "wrong" not in str(e.value)
    with pytest.raises(ch.ChannelError) as e2:
        asyncio.run(ch.SftpChannel(cfg(server, username="nobody"), {"password": PW}).ping())
    assert e2.value.code == "AUTH_FAILED"


def test_private_key_login_and_a_wrong_key(server):
    assert asyncio.run(ch.SftpChannel(cfg(server), {"private_key": server["key"]}).ping()).endswith("in /upload")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    other = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()).decode()
    with pytest.raises(ch.ChannelError) as e:
        asyncio.run(ch.SftpChannel(cfg(server), {"private_key": other}).ping())
    assert e.value.code == "AUTH_FAILED"
    with pytest.raises(ch.ChannelError) as e2:
        asyncio.run(ch.SftpChannel(cfg(server), {"private_key": "not a key"}).ping())
    assert e2.value.status == 422


def test_closed_port_and_silent_server_time_out_with_a_clear_reason(server, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]
    with pytest.raises(ch.ChannelError) as e:
        asyncio.run(ch.SftpChannel(cfg(server, port=closed), {"password": PW}).ping())
    assert e.value.code == "CONNECT_FAILED"
    # a server that accepts the connection and never says anything
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    held = []
    threading.Thread(target=lambda: held.append(srv.accept()), daemon=True).start()
    monkeypatch.setattr(ch, "CONNECT_TIMEOUT", 2)
    t0 = time.time()
    with pytest.raises(ch.ChannelError) as e2:
        asyncio.run(ch.SftpChannel(cfg(server, port=srv.getsockname()[1]), {"password": PW}).ping())
    srv.close()
    assert e2.value.code in ("TIMEOUT", "CONNECT_FAILED") and time.time() - t0 < 15
