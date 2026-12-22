"""The stored-secret formats, pinned by value across the five copies (#351, #350).

``parity_crypto.py`` pins that the copies are one design; this pins the bytes:
a known secret derives a known ``enc:v2:`` key per module (RFC 5869 HKDF-SHA256,
no salt, ``info = <package>:settings``), the five keys differ from each other
and from the 0.0.15 ``enc:v1:`` key, and each copy still opens a ``v1`` token
made the 0.0.15 way. A change here strands every stored secret.
"""

from __future__ import annotations

import json
from base64 import urlsafe_b64encode
from hashlib import sha256

import pytest
from cryptography.fernet import Fernet
from simple_module_hosting.auth.sealed_secrets import clear_env_cache
from sm_ai.core import crypto as ai_crypto
from sm_billing.core import crypto as billing_crypto
from sm_events.core import crypto as events_crypto
from sm_newsletter.core import crypto as newsletter_crypto
from sm_notifications.core import crypto as notifications_crypto
from sm_records.core import crypto as records_crypto
from sm_webhooks.core import crypto as webhooks_crypto

SECRET = "known-answer-secret"

# Computed independently (hmac + hashlib, RFC 5869) when the format was set.
V2_KEYS = {
    ai_crypto: "W2Yh0coaqyeRO3XsFj33EYUfd_hXaKo1ciNOckuk8LQ=",
    billing_crypto: "jyW-hNbxkQSmj-bydTrm4H16M1RJp3qx3C7DIKNIyBs=",
    newsletter_crypto: "AsZ9KyOIPI705H9TmiCwXEv4K1TZOJjmjSrbx0tV7r0=",
    records_crypto: "GoG28-KcF8RMX3djVR8r8wd97TD1MyWw4KFrqLOEoFg=",
    events_crypto: "DLqLL-3pTseoN3xojfNR3jpEWsSRLXctHFu8SJyJ1Kk=",
    notifications_crypto: "FPg75z79iIoghMrj63O_G5EnFE9FRo07EuldomoC21Y=",
    webhooks_crypto: "lxBnoVeHHsSyi6W7VL8Z2XsSVvYYfoL3NGqZRJfI8qg=",
}
V1_KEY = "Sj9vsKUhF1xNVvEk7w0eDWmR2wqDLx5Z7kw0EvtfwbY="
MODULES = list(V2_KEYS)
IDS = [m.__name__.split(".")[0] for m in MODULES]


@pytest.fixture(autouse=True)
def _known_secret(monkeypatch):
    monkeypatch.delenv("SM_SECRET_KEY_PREVIOUS", raising=False)
    for module in MODULES:
        monkeypatch.setattr(module.sealed, "_app", None)
        monkeypatch.setattr(module.sealed, "_provider", lambda: SECRET)
    clear_env_cache()
    yield
    clear_env_cache()


@pytest.mark.parametrize("module", MODULES, ids=IDS)
def test_v2_key_is_the_known_answer(module):
    stored = module.encrypt_value("pw").removeprefix("enc:v2:")
    assert Fernet(V2_KEYS[module].encode()).decrypt(stored.encode()) == b"pw"
    legacy = "enc:v1:" + Fernet(V1_KEY.encode()).encrypt(b"old").decode()
    assert module.decrypt_value(legacy, "field") == "old"


def test_every_module_has_its_own_key():
    keys = set(V2_KEYS.values()) | {V1_KEY}
    assert len(keys) == len(MODULES) + 1


@pytest.mark.parametrize("module", MODULES, ids=IDS)
def test_a_v1_token_made_the_0_0_15_way_still_opens(module):
    legacy = Fernet(urlsafe_b64encode(sha256(SECRET.encode()).digest()))
    stored = "enc:v1:" + legacy.encrypt(b"pw").decode()
    assert module.decrypt_value(stored, "field") == "pw"


@pytest.mark.parametrize("module", MODULES, ids=IDS)
def test_writes_are_v2_under_the_known_key(module):
    stored = module.encrypt_value("pw")
    assert stored.startswith("enc:v2:")
    assert Fernet(V2_KEYS[module].encode()).decrypt(stored[7:].encode()) == b"pw"


def test_one_modules_token_does_not_open_in_another():
    stored = ai_crypto.encrypt_value("pw")
    with pytest.raises(billing_crypto.BillingKeyUnreadableError):
        billing_crypto.decrypt_value(stored, "stripe_secret_key")


@pytest.mark.parametrize("module", MODULES, ids=IDS)
@pytest.mark.parametrize("as_json", [False, True], ids=["bare", "json"])
def test_a_whitespace_padded_old_key_still_opens(module, monkeypatch, as_json):
    """A previous key is used exactly as given: the secret it replaces may carry
    leading or trailing whitespace, and a trimmed key would open nothing."""
    old = "  padded-old-key \t"
    monkeypatch.setattr(module.sealed, "_app", None)
    monkeypatch.setattr(module.sealed, "_provider", lambda: old)
    stored = module.encrypt_value("pw")
    monkeypatch.setattr(module.sealed, "_app", None)
    monkeypatch.setattr(module.sealed, "_provider", lambda: SECRET)
    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", json.dumps([old]) if as_json else old)
    assert module.decrypt_value(stored, "field") == "pw"


MALFORMED = '["leaky-old-key"'


@pytest.mark.parametrize("module", MODULES, ids=IDS)
def test_a_malformed_previous_never_breaks_what_the_current_key_opens(module, monkeypatch):
    v2 = module.encrypt_value("pw")
    legacy = Fernet(urlsafe_b64encode(sha256(SECRET.encode()).digest()))
    v1 = "enc:v1:" + legacy.encrypt(b"pw1").decode()
    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", MALFORMED)
    assert module.decrypt_value(v2, "field") == "pw"
    assert module.decrypt_value(v1, "field") == "pw1"
    assert module.reencrypt_value(v2, "field") is None


@pytest.mark.parametrize("module", MODULES, ids=IDS)
def test_a_malformed_previous_fails_a_value_that_needs_it(module, monkeypatch):
    monkeypatch.setattr(module.sealed, "_app", None)
    monkeypatch.setattr(module.sealed, "_provider", lambda: "an-old-key")
    old = module.encrypt_value("pw")
    monkeypatch.setattr(module.sealed, "_app", None)
    monkeypatch.setattr(module.sealed, "_provider", lambda: SECRET)
    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", MALFORMED)
    with pytest.raises(RuntimeError) as exc:
        module.decrypt_value(old, "field")
    assert "SM_SECRET_KEY_PREVIOUS" in str(exc.value)
    assert "leaky-old-key" not in str(exc.value)


def test_events_unreadable_error_carries_nothing():
    from sm_events.core.errors_subscriptions import SecretUnreadable

    stored = ai_crypto.encrypt_value("https://cal.example/private-TOKEN")
    with pytest.raises(SecretUnreadable) as exc:
        events_crypto.decrypt_value(stored, "url")
    assert "TOKEN" not in str(exc.value) + repr(exc.value)
