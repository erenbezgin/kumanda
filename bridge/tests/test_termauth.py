import base64
import hashlib
import hmac
import logging

import pytest

from kumanda_bridge import termauth
from kumanda_bridge.termauth import TerminalAuth, TerminalDisabled, TerminalLocked, check_transport, proof

KEY = bytes(range(32))
IDLE = 600


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Box:
    """An auth with a fake clock and a replaceable key."""

    def __init__(self, key=KEY):
        self.clock = Clock()
        self.key = key
        self.auth = TerminalAuth(lambda: self.key, IDLE, clock=self.clock)

    def unlock(self, conn="c1"):
        nonce = self.auth.challenge(conn)
        return self.auth.unlock(conn, nonce, proof(self.key, nonce))


def refused(reason, call, *args):
    with pytest.raises(TerminalLocked) as caught:
        call(*args)
    assert caught.value.reason == reason


def test_proof_is_hmac_sha256_over_the_prefixed_nonce():
    expected = hmac.new(KEY, b"kumanda-terminal-unlock-v1\x00abc", hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(proof(KEY, "abc") + "=") == expected


def test_right_proof_gives_a_random_grant_with_or_without_padding():
    box = Box()
    first = box.unlock()
    nonce = box.auth.challenge("c1")
    second = box.auth.unlock("c1", nonce, proof(KEY, nonce) + "=")
    assert first != second and len(first) >= 43
    box.auth.check(first)
    box.auth.check(second)


def test_token_alone_cannot_unlock():
    box = Box()
    nonce = box.auth.challenge("c1")
    # Everything a token holder knows: the nonce. No key, so no proof and no grant.
    for mac in (None, "", nonce, 42, "ş" * 10, "a" * 100, proof(b"\x00" * 32, nonce)):
        box.auth._bad_proofs = 0  # the lockout has its own test
        nonce = box.auth.challenge("c1")
        refused("bad_proof", box.auth.unlock, "c1", nonce, mac)
    for grant in (None, "", "guess", 42, ["x"]):
        refused("unlock_required", box.auth.resume, grant)
        refused("unlock_required", box.auth.check, grant)
        refused("unlock_required", box.auth.use, grant)


def test_nonce_single_use_expiring_and_connection_bound():
    box = Box()
    nonce = box.auth.challenge("c1")
    box.auth.unlock("c1", nonce, proof(KEY, nonce))
    refused("bad_proof", box.auth.unlock, "c1", nonce, proof(KEY, nonce))  # single use

    nonce = box.auth.challenge("c1")
    refused("bad_proof", box.auth.unlock, "c2", nonce, proof(KEY, nonce))  # another connection

    nonce = box.auth.challenge("c1")
    box.clock.now += termauth.NONCE_SECONDS
    refused("bad_proof", box.auth.unlock, "c1", nonce, proof(KEY, nonce))  # too old
    box.unlock()  # success resets the count of bad proofs, so the lockout stays out of this test

    nonce = box.auth.challenge("c1")
    refused("bad_proof", box.auth.unlock, "c1", nonce, "wrong")
    refused("bad_proof", box.auth.unlock, "c1", nonce, proof(KEY, nonce))  # used up by the wrong one

    old = box.auth.challenge("c1")
    box.auth.challenge("c1")
    refused("bad_proof", box.auth.unlock, "c1", old, proof(KEY, old))  # replaced

    nonce = box.auth.challenge("c1")
    box.auth.drop_connection("c1")
    box.auth._bad_proofs = 0
    refused("bad_proof", box.auth.unlock, "c1", nonce, proof(KEY, nonce))


def test_lockout_is_global():
    box = Box()
    for i in range(termauth.MAX_BAD_PROOFS - 1):
        refused("bad_proof", box.auth.unlock, f"c{i}", "x", "y")
    refused("too_many_attempts", box.auth.unlock, "c9", "x", "y")
    refused("too_many_attempts", box.auth.challenge, "new")
    box.clock.now += termauth.LOCKOUT_SECONDS - 1
    refused("too_many_attempts", box.auth.unlock, "new", "x", "y")
    box.clock.now += 1
    box.unlock("new")


def test_lockout_also_stops_a_right_proof():
    box = Box()
    nonce = box.auth.challenge("owner")
    for i in range(termauth.MAX_BAD_PROOFS):
        with pytest.raises(TerminalLocked):
            box.auth.unlock(f"c{i}", "x", "y")
    refused("too_many_attempts", box.auth.unlock, "owner", nonce, proof(KEY, nonce))


def test_idle_expiry_and_what_counts_as_use():
    box = Box()
    grant = box.unlock()
    box.clock.now += IDLE - 1
    box.auth.check(grant)  # neither a check nor a resume restarts the clock
    box.auth.resume(grant)
    assert box.auth.fresh(grant)
    box.clock.now += 1
    assert not box.auth.fresh(grant)
    refused("idle", box.auth.check, grant)  # enforced before expire() has run
    refused("idle", box.auth.resume, grant)
    refused("idle", box.auth.use, grant)
    assert box.auth.expire() == [grant]
    assert box.auth.expire() == []
    refused("unlock_required", box.auth.check, grant)


def test_use_restarts_the_idle_clock():
    box = Box()
    grant = box.unlock()
    for _ in range(3):
        box.clock.now += IDLE - 1
        box.auth.use(grant)
    assert box.auth.expire() == []


def test_not_paired_without_a_key():
    box = Box(key=None)
    assert not box.auth.paired
    refused("not_paired", box.auth.challenge, "c1")
    refused("not_paired", box.auth.unlock, "c1", "x", "y")


@pytest.mark.parametrize("new_key", [None, b"\x07" * 32])
def test_grants_end_with_the_key_that_made_them(new_key):
    box = Box()
    grant = box.unlock()
    box.key = new_key  # --new-key, or rotate-token deleting it
    refused("not_paired", box.auth.check, grant)
    assert box.auth.expire() == [grant]


def test_revoke_all_drops_grants_and_nonces():
    box = Box()
    grant = box.unlock()
    nonce = box.auth.challenge("c1")
    box.auth.revoke_all()
    refused("unlock_required", box.auth.check, grant)
    refused("bad_proof", box.auth.unlock, "c1", nonce, proof(KEY, nonce))


def test_nothing_secret_is_logged(caplog):
    caplog.set_level(logging.DEBUG)
    box = Box()
    nonce = box.auth.challenge("c1")
    mac = proof(KEY, nonce)
    grant = box.auth.unlock("c1", nonce, mac)
    for secret in (nonce, mac, grant):
        assert secret not in caplog.text


@pytest.mark.parametrize("peer", ["127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"])
def test_loopback_peers_may_use_the_terminal(peer):
    check_transport(peer, elevated=False)


@pytest.mark.parametrize("peer", ["192.168.1.20", "100.64.0.1", "::ffff:10.0.0.2", "0.0.0.0", "localhost", "", None])
def test_other_peers_are_refused(peer):
    with pytest.raises(TerminalDisabled) as caught:
        check_transport(peer, elevated=False)
    assert caught.value.reason == "insecure_transport"


def test_elevated_bridge_is_refused():
    with pytest.raises(TerminalDisabled) as caught:
        check_transport("127.0.0.1", elevated=True)
    assert caught.value.reason == "elevated"
