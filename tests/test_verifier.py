"""Tests for the static token verifier and the verifier factory."""

from __future__ import annotations

import pytest

from mempalace_teams.auth.verifier import (
    AuthError,
    StaticTokenVerifier,
    build_verifier,
)


def test_static_verifier_returns_principal():
    v = StaticTokenVerifier(
        {"tok-alice": {"sub": "alice", "tenant": "acme", "groups": ["eng"]}}
    )
    p = v.verify("tok-alice")
    assert p.sub == "alice"
    assert p.tenant == "acme"
    assert p.in_group("eng")


def test_static_verifier_rejects_unknown_token():
    v = StaticTokenVerifier({"tok-alice": {"sub": "alice", "tenant": "acme"}})
    with pytest.raises(AuthError):
        v.verify("nope")


def test_build_verifier_static():
    class Cfg:
        auth_mode = "static"
        static_tokens = {"t": {"sub": "u", "tenant": "acme"}}

    v = build_verifier(Cfg())
    assert v.verify("t").sub == "u"


def test_build_verifier_rejects_unknown_mode():
    class Cfg:
        auth_mode = "carrier-pigeon"
        static_tokens = {}

    with pytest.raises(ValueError):
        build_verifier(Cfg())
