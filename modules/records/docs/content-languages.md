# Records: content languages

Off by default, per host **and** per type. An install that leaves
`content_locales` at `["en"]` and never sets `translatable` on a type runs
exactly the code it ran before this existed: every record is in one language,
no screen offers another, and the public API behaves identically.

## Configure the host

```
python scripts/set_setting.py sm_records content_locales '["en","de"]'
python scripts/set_setting.py sm_records default_content_locale en
```

Both need a restart. Each tag must be a lowercase language tag (`en`, `de`,
`pt-br`), and the default must be one of them. Resolution from a query string
is case-insensitive — `?locale=DE` finds `de` — but the configured list is not,
so two spellings of one language can never address two different sets.

**These are this module's own settings, not `pagebuilder`'s.** `records` is
published on its own and a host may install either without the other, and the
two may legitimately publish in different language sets — an English-only
product catalogue beside a four-language marketing site is a real
configuration, not a mistake. A host that wants them aligned sets both:

```
python scripts/set_setting.py pagebuilder content_locales '["en","de"]'
python scripts/set_setting.py sm_records  content_locales '["en","de"]'
```

Both are distinct again from the host's `SM_I18N_SUPPORTED_LOCALES`, which
decides what language the *admin console* speaks rather than what the content
is published in.

## Turn it on for a type

`translatable` on a Record Type. Turning it **on** is additive — every
existing record already carries the default locale. Turning it **off** while
records in another locale exist is a `409` naming the count: those records
would otherwise stay in the database, keep their slug claims, keep answering
`?locale=`, and be unreachable from a UI that no longer offers their language.

## A record's language is fixed for its lifetime

There is no `locale` on `PUT /records/{uuid}` — a body carrying one is a `422`,
refused rather than quietly dropped. `POST /records` takes one (defaulting to
`default_content_locale`; a type that is not `translatable` accepts only that).
Everything after that is a **translation**: a whole sibling record, never a
per-field overlay.

| route | does |
|---|---|
| `POST /api/records/types/{key}/records/{uuid}/translations` | creates the sibling — `records.edit` plus the type's `allowed_roles` |
| `GET /api/records/types/{key}/records/{uuid}/translations` | lists the group, the record itself and trashed siblings included |
| `GET /api/records/types/{key}/records/{uuid}?translations=true` | the same list, on the record — never on the list endpoint, where it would be one query per row |

The new record joins the source's `translation_group`, copies its payload and
`position`, starts as a **draft** whatever the source's status, and gets a slug
regenerated *in the target locale* — suffixed `-2`, `-3`… if something there
already holds it. An explicit `slug` is used as given and refused with a `409`
if it is taken in that locale.

Refusals: a type that is not `translatable` (`409`), a locale that is not
configured (`422`, naming it), a source already in the target locale (`409`),
and a sibling that already holds that language (`409`) — **including a trashed
one**, which keeps its claim until it is purged or restored.

## What this buys, and what it costs

- **Slugs are unique per `(type, locale)`**, not per type. The same word is the
  address in both languages, because they are two documents at two addresses.
  Trash keeps its claim per locale, as it always did per type.
- **One record per `(translation_group, locale)`**, enforced by a unique index,
  so a double submit cannot produce two German siblings.
- **Deleting a record never touches its siblings.** A translation group is a
  grouping, not a cascade.
- **`locale` is a filterable, sortable fixed column** — `?filter=locale:eq:de`,
  `?sort=locale` — and is therefore a reserved field key. The admin list
  defaults to **all** locales, because an editor's question is "what exists",
  not "what exists in English".
- **`allowed_roles`, `is_public` and `on_delete` are type-level and
  locale-blind.**
- **`unique` is enforced among records that are not siblings.** A `unique`
  field is still unique across the whole type and across every language — two
  records in the same locale, or in two locales but in different translation
  groups, collide exactly as they did before. What is exempt is the group
  itself: records sharing a `translation_group` do not claim against each
  other, because a German product legitimately carries the English product's
  SKU. So a translation may copy a `unique` value (it copies the whole
  payload), editing the source afterwards leaves the sibling's now-stale copy
  alone, and a trashed sibling keeps its exemption while a trashed unrelated
  record still blocks.
- **There is no per-field translation**, no automatic translation, and no
  fallback on the public API: a missing `de` sibling is a `404` for
  `?locale=de`, not the `en` record in disguise.
- **There are no locale-scoped redirects.** Records have no public *pages* —
  only a JSON API keyed by uuid and slug — so a rename strands no URL the way
  a page rename does.

## Dropping a content language

**Removing a tag from `content_locales` is not refused at save**, deliberately
— the alternative makes a typo unfixable, and the records written in that
language are still perfectly good records. Here is exactly what happens to
them:

- the public listing stops naming the language (`?locale=de` is a `400`
  listing the languages the site does publish);
- the public **by-uuid** read is a `404`, and the language switcher on a
  sibling stops advertising it. A language the site says it does not publish
  cannot go on being served;
- the **admin** API is untouched: the records list, read, edit, export and
  delete exactly as before. An operator has to be able to reach them, which is
  the whole reason the save is not refused;
- `/health/ready` degrades with an `orphaned_locales: {default/de: 12}` detail
  naming each stranded language, per tenant, and how many records are in it.

The count is taken **once, at startup** (the framework's settings registry
offers no post-hydration hook to recompute it from), so it appears after the
restart the setting needs anyway. To find them at any time:

```
GET /api/records/types/{key}/records?filter=locale:eq:de
```

Then translate them into a language you do publish, or delete them. Adding the
tag back restores everything — nothing was rewritten.

## Export and import

The export gains `locale` and `translation_group` columns and the import reads
them back: a missing `locale` defaults to `default_content_locale` (a file
written before the install spoke more than one language is a file of
default-locale records), and a locale that is not configured is that row's
error. A row that asks to change an existing record's locale or move it
between groups is refused, exactly as `PUT` is.

**`translation_group` is carried verbatim but not taken on trust.** A group is
a uniqueness exemption (see above), so a row that *creates* a record may name
only a group it is entitled to: its own `uuid`, a group another row of the
same file also carries (a translated pair travelling together — an export of a
group always contains the whole group), or a group this type does not have
yet. Naming a group this type already holds and the file does not describe is
a row error:

```
translation_group ab03… names a group not in this file; create translations
through POST /api/records/types/art/records/{uuid}/translations
```

Another *type*'s group is not a collision and not a forgery: groups are scoped
by type everywhere that reads one, index included.
