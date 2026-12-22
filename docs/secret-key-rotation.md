# Rotating `SM_SECRET_KEY`

`SM_SECRET_KEY` (the host's `secret_key`) does two jobs. It signs things — the
session cookie and a handful of links and tokens — and seven modules encrypt the
credentials they store with a key derived from it:

| Module | Encrypted at rest |
|---|---|
| ai | `chat_api_key`, `embedding_api_key` |
| billing | `stripe_secret_key`, `stripe_webhook_secret` |
| newsletter | `smtp_password` |
| notifications | `vapid_private_key` |
| records | `public_submissions_captcha_secret` |
| events | the subscription address, column `events_subscription.url_enc` (every tenant's rows, not a setting) |
| webhooks | endpoint signing secrets, columns `webhooks_endpoint.signing_secret` and `previous_signing_secret` (every tenant's rows, not a setting) |

They are stored `enc:v2:<Fernet token>`, each module under its own key (HKDF-SHA256
of the secret, with the module's package as the info string). Since 0.0.16 every
module also decrypts with the keys in **`SM_SECRET_KEY_PREVIOUS`**, which is what
makes a rotation possible without re-entering every credential (#351).
Newsletter unsubscribe, open and click links, records confirmation and unsubscribe
links, and records form tokens also verify with retained keys (#366). New tokens
and encrypted settings always use the current key.

## What a rotation does not cover

Retaining the old key preserves the credentials and signed links listed above.
These other uses still change after the switch:

- **every session is signed out** (the session cookie);
- **images' direct-upload tickets** in flight;
- the **keyed hashes** derived from the secret (records' `sm_ip_hash`, analytics'
  visitor hashes) change, so new rows do not match old ones.

Plan the rotation for a quiet period. Retaining a key does not extend token age
limits or undo subscriber nonce revocation. Removing it revokes its issued forms
and links: records confirmation links fail, while unsubscribe and newsletter
tracking routes keep their indistinguishable public responses but do nothing.

## `SM_SECRET_KEY_PREVIOUS`

One retired key, or a JSON list of them (newest first):

```
SM_SECRET_KEY_PREVIOUS=old-key
SM_SECRET_KEY_PREVIOUS=["old-key", "older-key"]
```

The framework's own `SM_PREVIOUS_SECRET_KEYS` (comma-separated or a JSON list) works for
stored credentials and unsubscribe tokens too, and its keys are tried first.

`SM_SECRET_KEY_PREVIOUS` is read from the process environment, else from the project `.env` (the one
the framework's `BootstrapSettings` locates), and only when a stored value does
not open or a signed token does not verify with the current key — the current
host key is always tried first. A value
starting with `[` that is not a JSON list of strings is an error naming the
variable, never its value: it does not affect values the current key opens, but
every value or token that needs a previous key fails with it until the variable is
fixed, and `scripts/reencrypt_secrets.py` refuses to run (writing nothing).
Unlike `SM_SECRET_KEY` there is no database fallback: previous keys exist only where you put them, and a host that injects
`secret_key` in code still gives previous keys through this variable.

## Procedure

1. **Generate a new key.**

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. **Set both variables everywhere the app runs**: the web process, every Celery
   worker and beat, and the shell you run the script from:

   ```
   SM_SECRET_KEY=<new>
   SM_SECRET_KEY_PREVIOUS=<old>
   ```

   If the old key was never in the environment — the host generated it and
   stored it as the `host.secret_key` settings row — copy that row's value as the
   previous key. Then either keep `SM_SECRET_KEY` set from now on (the
   environment wins over the row), or overwrite the row with the new key.

3. **Restart** the web process, workers and beat. Everyone is signed out (see
   above). Stored credentials keep working: they open with the previous key.

4. **Re-encrypt** the stored credentials under the new key, from the repo root:

   ```bash
   uv run python scripts/reencrypt_secrets.py --dry-run
   uv run python scripts/reencrypt_secrets.py
   ```

   The dry run lists every row and what it needs (`rotate`, `upgrade` for a
   0.0.15 `enc:v1:` value, `seal` for one stored in the clear, `current`,
   `empty`) without writing. The real run is all or nothing: if any row cannot be
   decrypted with the keys given, or belongs to a module that is not installed,
   it lists them and writes nothing. It never prints a value, and running it
   again is a no-op. `--no-seal-plaintext` leaves values stored in the clear as
   they are.

   Billing's generic Settings screen and `scripts/set_setting.py` now seal both
   Stripe secrets. The CLI takes a JSON string, for example
   `uv run python scripts/set_setting.py sm_billing stripe_secret_key '"sk_test_example"'`.
   The framework's raw `smpy settings import-from-env` bypasses validated
   serializers and can still store plaintext; run this cleanup afterwards.

   A host built from the published modules, without this repo's `scripts/`,
   re-enters each credential instead: the AI page, billing's connection screen,
   newsletter's SMTP password, notifications' VAPID private key, and records'
   CAPTCHA secret on the Settings screen; events' subscription addresses are
   re-entered in each calendar's Subscriptions dialog; and webhook endpoints
   are rotated from `/admin/webhooks` (which generates a fresh signing secret
   sealed under the current key and keeps the previous secret valid during the
   configured grace window — coordinate the new secret with each receiver, and
   re-enable any endpoint that was auto-disabled). A save always writes
   the current format under the current key.

5. **Restart** again, so no process holds a value it decrypted before step 4.

6. **Decide how long to retain each old key.** Re-encryption cannot re-sign
   links already delivered. Newsletter and records unsubscribe links do not
   expire, so preserving all of them requires retaining their signing keys
   indefinitely. Records form tokens and confirmation links retain their
   original age limits. Remove a retired key only when revoking its remaining
   links is acceptable. **Remove a compromised key promptly**, even if doing so
   breaks old links.

7. **When removing a retired key, remove it everywhere and restart.**
   Anything the script did not re-encrypt is now unreadable: the modules say so
   (ai's `AiKeyUnreadableError`, billing's `BillingKeyUnreadableError`,
   newsletter's `smtp_password_unreadable`, notifications'
   `NotificationsKeyUnreadableError` / skipped `push_not_configured`, records'
   `503 captcha_unavailable`, events' subscription `url_unreadable`, which
   disables that subscription until its address is entered again, and webhooks'
   `WebhooksKeyUnreadableError` / `secret_unreadable`, which marks the delivery
   dead and disables that endpoint until its secret is rotated and the endpoint
   is re-enabled), naming the field, never the value.

## Formats

| Stored value | Read as |
|---|---|
| `enc:v2:…` | written since 0.0.16; opened with `SM_SECRET_KEY`, then each previous key |
| `enc:v1:…` | written by 0.0.15 and earlier (SHA-256 of the secret); still read, with one warning per field, **until 0.1.0** — re-encrypt or re-save it before then |
| another `enc:` prefix | refused as unreadable, never used as plaintext |
| no prefix | plaintext, with one warning per field (records encrypts its row at startup) |

Downgrading to 0.0.15 after anything wrote `enc:v2:` leaves those values
unreadable to 0.0.15; re-enter them after the downgrade.
