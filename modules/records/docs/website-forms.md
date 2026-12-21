# Records: public forms and newsletters

A record type can take submissions from the website (#101): a **contact
form**, where every submission becomes a record, or a **newsletter list**,
one record per address with a double opt-in. Nothing changes for a type until
it opts in.

**Set one up.** *Record types → New type → Start from a preset* gives the
*Contact form* (name, email, enquiry, message, and a `triage` select for your
own workflow) or the *Newsletter list*. On the type editor's *Website
submissions* card, tick the fields visitors fill in, add who is notified, set
the consent text per content language, and switch on *Accept submissions from
the website*. Then put the **Form (Records)** block (`RecordForm`) on a page,
or in the site header or footer, and choose the type. Without pagebuilder the
same form can be built against the headless API (`docs/api-reference.md`,
*Website submissions*).

**The type is the trust anchor.** The block only names a type and words the
form for its page (title, button, thank-you message, per-page field labels).
Which fields are public, their validation, the consent text and the recipients
all live on the type; nothing the server relies on travels in page JSON. The
block fetches the form's definition live on every page view, so an edited
label or a newly ticked field shows at once, and a visitor who loaded the form
before an edit is asked to check it and send again.

**System fields.** A submission's `sm_*` fields — source page and block,
language, a keyed hash of the IP address, user agent, the consent text the
visitor saw, spam reason, when it was notified; for a list, the address,
status and consent proof — are written by the server only. The record editor
shows them read-only in *Submission details*; export includes them, except
the internal `sm_nonce`.

**Spam is the trash.** A submission with too many links is stored straight
into the trash, marked `links`, with nobody notified; *Mark as spam* does the
same by hand and *Not spam* brings it back and sends the notification.
Emptying the trash deletes spam.

**Newsletter.** A signup is `pending` until the visitor presses *Confirm* on
the page the confirmation email links to (opening the link changes nothing);
every answer to a signup is the same, so nobody can probe who is on the list.
Unsubscribing keeps the address as `unsubscribed`, with its consent proof
removed, so it is never signed up again without a fresh confirmation.

**Abuse.** A honeypot, a signed form token with a minimum fill time, an
origin check, a body cap, per-IP and per-type rate limits and a per-address
confirmation budget are always on. An optional CAPTCHA (Cloudflare Turnstile
or hCaptcha) is off by default; its widget script loads dynamically under the
host's nonce CSP (`'strict-dynamic'`) and records contributes the provider's
`frame-src` and `connect-src` origins automatically — keep pagebuilder's
`public_csp` limited to `frame-ancestors` (records warns at startup if
`public_csp` adds loading directives that would conflict with it).

**Retention.** Contact-form submissions older than the type's *Keep
submissions for (days)* (365 by default, 0 keeps them) and newsletter signups
never confirmed within *Delete unconfirmed signups after (days)* (30) of
signing up — or of coming back after unsubscribing; a repeated signup does not
extend it — are deleted by an hourly sweep, together with their revisions and
the record of who their email reached. A record another type references with
`on_delete: restrict` is skipped, not forced.

**Privacy.** Revisions hold copies of what was submitted; a purge removes
them too. To erase one person, filter each form or list by their address
(`email` or `sm_email`), select all, and purge. Records' `records.view` is
broad on purpose: set the type's `allowed_roles` to decide who can read
submissions — the card warns while it is empty. The notification email is the
one place field values leave the database.
