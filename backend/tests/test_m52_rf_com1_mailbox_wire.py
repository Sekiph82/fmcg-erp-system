"""M52 RF COM-1: the shared-mailbox service speaks real IMAP4 / SMTP to an in-process simulator (no monkeypatch of the protocol code).

check_login / fetch_new / smtp_send of email_mailbox_service run unchanged (imaplib + smtplib, blocking) against
tests/provider_sim/mailbox_imap_smtp_app.MailSim on 127.0.0.1 ephemeral ports, with real STARTTLS against a throw-away certificate
(certificate and host-name checks stay on; only the trust anchor and the "public hosts only / mail ports only" guard, which has its
own test, are pointed at the simulator). No database and no flag needed. Synthetic POVU data only.
"""
from __future__ import annotations

import socket
import ssl
from email.message import EmailMessage as Mime
from types import SimpleNamespace

import pytest

from app.services import email_mailbox_service as mbx
from tests.provider_sim.mailbox_imap_smtp_app import MailSim, make_cert

HOST, USER, PASSWORD = "127.0.0.1", "sales@povu.example", "app-password-1"


@pytest.fixture
def sim(tmp_path, monkeypatch):
    cert, key, pem = make_cert(tmp_path)
    s = MailSim(USER, PASSWORD, cert, key).start()
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cadata=pem)
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    monkeypatch.setattr(mbx, "ssl", SimpleNamespace(create_default_context=lambda: ctx))
    monkeypatch.setattr(mbx, "validate_host", lambda *a, **k: None)
    yield s
    s.stop()


def _mail(uid, subject="Order: POVU AllClean 1 L x 20", body="20 cartons please"):
    m = Mime()
    m["Message-ID"], m["From"], m["To"], m["Subject"] = f"<w{uid}@shops.example>", "Mama Duka <duka@shops.example>", USER, subject
    m["Date"] = "Fri, 20 Nov 2026 09:00:00 +0300"
    m.set_content(body)
    return m.as_bytes()


def _before(log, proto, first, second):
    verbs = [v for p, v in log if p == proto]
    return first in verbs and second in verbs and verbs.index(first) < verbs.index(second)


def _free_port():
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def test_login_runs_starttls_before_credentials_and_refuses_wrong_password(sim):
    mbx.check_login(HOST, sim.imap_port, HOST, sim.smtp_port, USER, PASSWORD)
    assert _before(sim.log, "IMAP", "STARTTLS", "LOGIN") and _before(sim.log, "IMAP", "LOGIN", "LOGOUT")
    assert _before(sim.log, "SMTP", "STARTTLS", "AUTH PLAIN") and ("SMTP", "QUIT") in sim.log     # the password never crossed in clear text
    with pytest.raises(mbx.MailboxError, match="IMAP login failed: the mail server refused the login"):
        mbx.check_login(HOST, sim.imap_port, HOST, sim.smtp_port, USER, "wrong")


def test_fetch_new_over_the_wire_uids_validity_and_batches(sim):
    sim.mailbox = [(1, _mail(1)), (2, _mail(2, "Re: Order")), (4, _mail(4, "Price list"))]          # UID 3 was expunged
    validity, got = mbx.fetch_new(HOST, sim.imap_port, USER, PASSWORD, None, None)
    assert validity == 7 and [u for u, _ in got] == [1, 2, 4] and got[0][1] == sim.mailbox[0][1]
    assert mbx.parse(got[2][1]).subject == "Price list" and mbx.parse(got[0][1]).from_email == "duka@shops.example"
    assert [u for u, _ in mbx.fetch_new(HOST, sim.imap_port, USER, PASSWORD, 7, 2)[1]] == [4]       # only newer than the last UID
    assert mbx.fetch_new(HOST, sim.imap_port, USER, PASSWORD, 7, 4)[1] == []                        # server answers "5:*" with UID 4: filtered
    assert [u for u, _ in mbx.fetch_new(HOST, sim.imap_port, USER, PASSWORD, 6, 4)[1]] == [1, 2, 4]  # UIDVALIDITY changed: everything again
    sim.mailbox.append((5, _mail(5)))
    assert [u for u, _ in mbx.fetch_new(HOST, sim.imap_port, USER, PASSWORD, 7, 4)[1]] == [5]
    assert sim.examined_readonly and all(sim.examined_readonly)                                      # never opens the mailbox read-write
    assert sim.fetch_args and all("BODY.PEEK[]" in a for a in sim.fetch_args)                       # reading does not mark mail as seen
    with pytest.raises(mbx.MailboxError, match="IMAP sync failed: the mail server refused the login"):
        mbx.fetch_new(HOST, sim.imap_port, USER, "wrong", None, None)

    sim.mailbox = [(u, _mail(u, f"POVU mail {u}")) for u in range(1, 261)]
    first = mbx.fetch_new(HOST, sim.imap_port, USER, PASSWORD, None, None)[1]
    assert len(first) == mbx.FIRST_SYNC_LIMIT and first[0][0] == 61 and first[-1][0] == 260         # first sync: the newest 200
    later = mbx.fetch_new(HOST, sim.imap_port, USER, PASSWORD, 7, 10)[1]
    assert len(later) == mbx.BATCH_LIMIT and later[0][0] == 11 and later[-1][0] == 210              # later runs: oldest 200 first, rest next run


def test_smtp_send_authenticates_and_delivers_the_message(sim):
    m = Mime()
    m["From"], m["To"], m["Subject"] = USER, "duka@shops.example", "Re: Order: POVU AllClean 1 L x 20"
    m["Message-ID"], m["In-Reply-To"] = "<reply-1@povu.example>", "<w2@shops.example>"
    m.set_content("Yes, Friday.")
    mbx.smtp_send(HOST, sim.smtp_port, USER, PASSWORD, m)
    assert _before(sim.log, "SMTP", "STARTTLS", "AUTH PLAIN") and _before(sim.log, "SMTP", "AUTH PLAIN", "DATA")
    assert len(sim.sent) == 1 and sim.sent[0].mail_from == USER and sim.sent[0].rcpts == ["duka@shops.example"]
    back = mbx.parse(sim.sent[0].raw)
    assert back.message_id == "<reply-1@povu.example>" and back.in_reply_to == "<w2@shops.example>"
    assert back.subject == "Re: Order: POVU AllClean 1 L x 20" and "Yes, Friday." in back.text

    # one of two recipients refused: the mail still goes to the other; all refused: a clear error and nothing delivered
    sim.refuse = {"gone@shops.example"}
    m2 = Mime()
    m2["From"], m2["To"], m2["Subject"] = USER, "gone@shops.example, kiosk@shops.example", "POVU price list"
    m2.set_content("Prices attached later.")
    mbx.smtp_send(HOST, sim.smtp_port, USER, PASSWORD, m2)
    assert sim.sent[-1].rcpts == ["kiosk@shops.example"]
    m3 = Mime()
    m3["From"], m3["To"], m3["Subject"] = USER, "gone@shops.example", "POVU price list"
    m3.set_content("x")
    with pytest.raises(mbx.MailboxError, match="refused a recipient"):
        mbx.smtp_send(HOST, sim.smtp_port, USER, PASSWORD, m3)
    assert len(sim.sent) == 2
    with pytest.raises(mbx.MailboxError, match="Sending failed: the mail server refused the login"):
        mbx.smtp_send(HOST, sim.smtp_port, USER, "wrong", m)
    assert len(sim.sent) == 2


def test_unreachable_server_is_a_clear_error_not_a_crash(sim):
    port = _free_port()
    with pytest.raises(mbx.MailboxError, match="could not connect"):
        mbx.fetch_new(HOST, port, USER, PASSWORD, None, None)
    with pytest.raises(mbx.MailboxError, match="could not connect"):
        mbx.check_login(HOST, port, HOST, port, USER, PASSWORD)
    m = Mime()
    m["From"], m["To"], m["Subject"] = USER, "duka@shops.example", "x"
    m.set_content("x")
    with pytest.raises(mbx.MailboxError, match="could not connect"):
        mbx.smtp_send(HOST, port, USER, PASSWORD, m)
