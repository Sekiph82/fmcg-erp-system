"""Local IMAP4 + SMTP simulator for the shared-mailbox service (M52 RF COM-1). Synthetic, loopback only.

A tiny asyncio server (own thread, own event loop, ephemeral ports on 127.0.0.1) that speaks the official command subset the
service really uses over the wire, with imaplib / smtplib as clients:

  IMAP4rev1: CAPABILITY, STARTTLS, LOGIN, SELECT/EXAMINE, UID SEARCH UID a:b|*, UID FETCH n (BODY.PEEK[]), LOGOUT, NOOP.
             LOGIN is refused before STARTTLS (a real server does the same), UID a:* always includes the highest UID (RFC 3501).
  SMTP:      EHLO/HELO, STARTTLS, AUTH PLAIN, MAIL FROM, RCPT TO (per-address refusal), DATA (dot-unstuffing), RSET, NOOP, QUIT.
             AUTH and MAIL are refused before STARTTLS.

TLS uses a throw-away self-signed certificate made by `make_cert` (cryptography); the test points the client's trust store at it, so
certificate and host-name checks of the service stay switched on. `log` is the wire evidence: ("IMAP"|"SMTP", VERB) in order.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import ipaddress
import re
import ssl
import threading
from types import SimpleNamespace


def make_cert(directory) -> tuple[str, str, str]:
    """(cert_path, key_path, cert_pem) for 127.0.0.1 / localhost, valid one day."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "povu-mail-sim.local")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1")), x509.DNSName("localhost")]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, crl_sign=False, encipher_only=False,
                                         decipher_only=False), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    cert_path, key_path = f"{directory}/sim-cert.pem", f"{directory}/sim-key.pem"
    with open(cert_path, "wb") as f:
        f.write(pem)
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return cert_path, key_path, pem.decode()


class MailSim:
    """One mailbox + one outbound relay behind a single login."""

    def __init__(self, user: str, password: str, cert_path: str, key_path: str, uidvalidity: int = 7):
        self.user, self.password, self.uidvalidity = user, password, uidvalidity
        self.mailbox: list[tuple[int, bytes]] = []          # (uid, raw RFC 822 message) in INBOX
        self.sent: list[SimpleNamespace] = []               # accepted SMTP transactions: mail_from, rcpts, raw
        self.refuse: set[str] = set()                       # RCPT TO addresses answered with 550
        self.log: list[tuple[str, str]] = []
        self.examined_readonly: list[bool] = []             # one entry per SELECT/EXAMINE
        self.fetch_args: list[str] = []
        self.imap_port = self.smtp_port = 0
        self._ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._ssl.load_cert_chain(cert_path, key_path)
        self._ready, self._thread, self._loop, self._stop = threading.Event(), None, None, None

    # -- lifecycle ---------------------------------------------------------------------------------------------------
    def start(self) -> "MailSim":
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(10):
            raise RuntimeError("mail simulator did not start")
        return self

    def stop(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread is not None:
            self._thread.join(5)

    def _run(self) -> None:
        loop = asyncio.SelectorEventLoop()      # selector loop on every OS: start_tls is the best-trodden path there
        try:
            loop.run_until_complete(self._main())
        finally:
            loop.close()

    async def _main(self) -> None:
        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        imap = await asyncio.start_server(self._imap, "127.0.0.1", 0)
        smtp = await asyncio.start_server(self._smtp, "127.0.0.1", 0)
        self.imap_port, self.smtp_port = imap.sockets[0].getsockname()[1], smtp.sockets[0].getsockname()[1]
        self._ready.set()
        await self._stop.wait()
        imap.close()
        smtp.close()

    # -- IMAP --------------------------------------------------------------------------------------------------------
    async def _imap(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        def send(s) -> None:
            w.write(s if isinstance(s, bytes) else s.encode())

        tls = authed = selected = False
        try:
            send("* OK POVU mail simulator ready\r\n")
            while True:
                line = await r.readline()
                if not line:
                    break
                tag, _, rest = line.decode("utf-8", "replace").rstrip("\r\n").partition(" ")
                verb, _, args = rest.partition(" ")
                verb = verb.upper()
                self.log.append(("IMAP", verb + (" " + args.split(" ", 1)[0].upper() if verb == "UID" else "")))
                if verb == "CAPABILITY":
                    send("* CAPABILITY IMAP4rev1" + ("" if tls else " STARTTLS LOGINDISABLED") + (" AUTH=PLAIN" if tls else "") + "\r\n")
                    send(f"{tag} OK CAPABILITY completed\r\n")
                elif verb == "NOOP":
                    send(f"{tag} OK NOOP completed\r\n")
                elif verb == "STARTTLS" and not tls:
                    send(f"{tag} OK Begin TLS negotiation now\r\n")
                    await w.drain()
                    await w.start_tls(self._ssl)
                    tls = True
                elif verb == "LOGIN":
                    # imaplib sends LOGIN <user as-is> "<quoted password>": accept atoms and quoted strings alike
                    creds = [re.sub(r"\\(.)", r"\1", m[1:-1] if m[:1] == '"' else m)
                             for m in re.findall(r'"(?:[^"\\]|\\.)*"|\S+', args)]
                    if not tls:
                        send(f"{tag} NO [PRIVACYREQUIRED] STARTTLS first\r\n")
                    elif creds == [self.user, self.password]:
                        authed = True
                        send(f"{tag} OK LOGIN completed\r\n")
                    else:
                        send(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials\r\n")
                elif verb in ("SELECT", "EXAMINE") and authed:
                    selected = True
                    self.examined_readonly.append(verb == "EXAMINE")
                    top = max((u for u, _ in self.mailbox), default=0)
                    send(f"* {len(self.mailbox)} EXISTS\r\n* 0 RECENT\r\n* OK [UIDVALIDITY {self.uidvalidity}] UIDs valid\r\n"
                         f"* OK [UIDNEXT {top + 1}] Predicted next UID\r\n"
                         f"{tag} OK [{'READ-ONLY' if verb == 'EXAMINE' else 'READ-WRITE'}] {verb} completed\r\n")
                elif verb == "UID" and selected:
                    sub, _, rest2 = args.partition(" ")
                    sub = sub.upper()
                    uids = sorted(u for u, _ in self.mailbox)
                    if sub == "SEARCH":
                        m = re.search(r"UID (\d+):(\*|\d+)", rest2)
                        lo, hi = (int(m.group(1)), m.group(2)) if m else (1, "*")
                        top = uids[-1] if uids else 0
                        if hi == "*" and lo > top:
                            found = [top] if uids else []                         # RFC 3501: "n:*" always contains the highest UID
                        else:
                            found = [u for u in uids if lo <= u <= (top if hi == "*" else int(hi))]
                        send("* SEARCH" + "".join(f" {u}" for u in found) + "\r\n" + f"{tag} OK UID SEARCH completed\r\n")
                    elif sub == "FETCH":
                        n = int(rest2.split(" ", 1)[0])
                        self.fetch_args.append(rest2)
                        raw = dict(self.mailbox).get(n)
                        if raw is not None:
                            send(f"* {uids.index(n) + 1} FETCH (UID {n} BODY[] {{{len(raw)}}}\r\n".encode() + raw + b")\r\n")
                        send(f"{tag} OK UID FETCH completed\r\n")
                    else:
                        send(f"{tag} BAD unsupported UID command\r\n")
                elif verb == "LOGOUT":
                    send(f"* BYE POVU mail simulator closing\r\n{tag} OK LOGOUT completed\r\n")
                    await w.drain()
                    break
                else:
                    send(f"{tag} BAD command not supported in this state\r\n")
                await w.drain()
        except (ConnectionError, ssl.SSLError, asyncio.IncompleteReadError, OSError):
            pass
        finally:
            w.close()

    # -- SMTP --------------------------------------------------------------------------------------------------------
    async def _smtp(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        def send(s: str) -> None:
            w.write(s.encode())

        tls = authed = False
        mail_from, rcpts = None, []
        try:
            send("220 sim.povu.test ESMTP POVU mail simulator\r\n")
            await w.drain()
            while True:
                line = await r.readline()
                if not line:
                    break
                cmd = line.decode("utf-8", "replace").rstrip("\r\n")
                verb = cmd.split(" ", 1)[0].upper()
                self.log.append(("SMTP", verb + (" PLAIN" if verb == "AUTH" else "")))
                if verb in ("EHLO", "HELO"):
                    feats = ["AUTH PLAIN"] if tls else ["STARTTLS"]
                    send("250-sim.povu.test\r\n" + "".join(f"250 {f}\r\n" if i == len(feats) - 1 else f"250-{f}\r\n" for i, f in enumerate(feats)))
                elif verb == "STARTTLS" and not tls:
                    send("220 2.0.0 Ready to start TLS\r\n")
                    await w.drain()
                    await w.start_tls(self._ssl)
                    tls = True
                    authed, mail_from, rcpts = False, None, []
                elif verb == "AUTH":
                    parts = cmd.split()
                    ok = False
                    if tls and len(parts) == 3 and parts[1].upper() == "PLAIN":
                        try:
                            _, user, pw = base64.b64decode(parts[2]).decode().split("\0")
                            ok = (user, pw) == (self.user, self.password)
                        except Exception:
                            ok = False
                    authed = ok
                    send("235 2.7.0 Authentication successful\r\n" if ok else "535 5.7.8 Authentication credentials invalid\r\n")
                elif verb == "MAIL":
                    m = re.search(r"FROM:\s*<([^>]*)>", cmd, re.I)
                    if not authed:
                        send("530 5.7.0 Authentication required\r\n")
                    elif not m:
                        send("501 5.5.4 Syntax error\r\n")
                    else:
                        mail_from, rcpts = m.group(1), []
                        send("250 2.1.0 OK\r\n")
                elif verb == "RCPT":
                    m = re.search(r"TO:\s*<([^>]*)>", cmd, re.I)
                    if mail_from is None or not m:
                        send("503 5.5.1 Need MAIL first\r\n")
                    elif m.group(1).lower() in self.refuse:
                        send("550 5.1.1 No such user here\r\n")
                    else:
                        rcpts.append(m.group(1))
                        send("250 2.1.5 OK\r\n")
                elif verb == "DATA":
                    if not rcpts:
                        send("503 5.5.1 Need RCPT first\r\n")
                    else:
                        send("354 End data with <CR><LF>.<CR><LF>\r\n")
                        await w.drain()
                        data = await r.readuntil(b"\r\n.\r\n")
                        raw = data[:-3].replace(b"\r\n..", b"\r\n.")
                        self.sent.append(SimpleNamespace(mail_from=mail_from, rcpts=list(rcpts), raw=raw))
                        mail_from, rcpts = None, []
                        send("250 2.0.0 Queued\r\n")
                elif verb == "RSET":
                    mail_from, rcpts = None, []
                    send("250 2.0.0 OK\r\n")
                elif verb == "NOOP":
                    send("250 2.0.0 OK\r\n")
                elif verb == "QUIT":
                    send("221 2.0.0 Bye\r\n")
                    await w.drain()
                    break
                else:
                    send("502 5.5.2 Command not recognized\r\n")
                await w.drain()
        except (ConnectionError, ssl.SSLError, asyncio.IncompleteReadError, OSError):
            pass
        finally:
            w.close()
