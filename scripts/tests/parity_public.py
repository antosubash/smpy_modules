"""The public-surface copies of events and their siblings, and how they may differ (#127).

Split out of ``parity_families.py``, which appends these to ``FAMILIES``; the rules there apply
here: an allowance is a decision, and says why.
"""

from __future__ import annotations

from parity_support import Copy, Family

PB = "modules/pagebuilder/pagebuilder"
NEWS = "modules/news/news"
EVENTS = "modules/events/sm_events"

NEWSLETTER = "modules/newsletter/sm_newsletter"

RECORDS = "modules/records/sm_records"
NOTIFICATIONS = "modules/notifications/sm_notifications"

PUBLIC_FAMILIES: tuple[Family, ...] = (
    Family(
        "catalogue reader for server-side strings (records, events, notifications)",
        (
            Copy(f"{RECORDS}/public_submissions/strings.py", {"sm_records": "sm_pkg"}),
            Copy(f"{EVENTS}/reminders/strings.py", {"sm_events": "sm_pkg"}),
            Copy(f"{NOTIFICATIONS}/delivery/strings.py", {"sm_notifications": "sm_pkg"}),
        ),
        shared=("FALLBACK", "_flatten", "_catalogue", "_available", "catalogue_locale"),
    ),
    Family(
        "tenant a host resolved, for a token link (newsletter, events)",
        (
            Copy(f"{NEWSLETTER}/web/endpoints/public_tenant.py"),
            Copy(f"{EVENTS}/web/endpoints/public/_host_tenant.py"),
        ),
        shared=("HOST_SOURCES", "host_tenant"),
    ),
    Family(
        "public cache-control (pagebuilder, news)",
        (
            Copy(f"{PB}/web/public_cache.py", {"PagebuilderSettings": "Settings"}),
            Copy(f"{NEWS}/web/endpoints/public/_urls.py", {"NewsSettings": "Settings"}),
        ),
        shared=("cache_control", "etag_for"),
        differ={
            "etag_for": "A page's chrome also changes with the site layout and the nav list, "
            "so pagebuilder digests layout_updated_at and nav as well; an article has neither.",
        },
    ),
    Family(
        "content locales: resolve (pagebuilder, news)",
        (Copy(f"{PB}/core/locales.py"), Copy(f"{NEWS}/core/locales.py")),
        shared=("resolve",),
    ),
    Family(
        "public head injection (Python)",
        (
            Copy(f"{NEWS}/web/endpoints/public/_head.py"),
            Copy(f"{EVENTS}/web/endpoints/public/_head.py"),
        ),
        shared=("_CLOSE_HEAD", "_EXISTING_TITLE", "_tag", "_alternate_links", "inject"),
    ),
    Family(
        "plugin loader: find the extensions module (images, events)",
        (
            Copy(
                "modules/images/sm_images/pipeline/extensions.py",
                messages=("images: entry-point package %r is not importable; skipped",),
            ),
            Copy(
                "modules/events/sm_events/calendar/plugins/extensions.py",
                {"constants.EXTENSIONS_MODULE": "EXTENSIONS_MODULE"},
                messages=("events: entry-point package %r is not importable; skipped",),
            ),
        ),
        shared=("_find",),
    ),
    Family(
        "page content locale hook (TypeScript, #423)",
        (
            Copy(f"{NEWS}/ui/hooks/useContentLocale.ts"),
            Copy(f"{EVENTS}/ui/blocks/useContentLocale.ts"),
        ),
        shared=("LocaleCarryingProps", "useContentLocale"),
    ),
    Family(
        "client link and frame URL safety (TypeScript, #364)",
        (
            Copy(f"{PB}/ui/utils/markdown-links.ts"),
            Copy(f"{NEWS}/ui/utils/safeLinks.ts"),
        ),
        shared=("CONTROL_CHAR", "hasAllowedScheme", "isSafeHref", "safeHref", "safeFrameSrc"),
        differ={
            "hasAllowedScheme": "News extracts SCHEME_PREFIX as a module constant and types "
            "schemes as readonly string[]; pagebuilder inlines the regex.",
            "safeHref": "Pagebuilder defaults unsafe/empty hrefs to a '#' fallback so anchor "
            "elements stay rendered; news returns '' (no link), trims, and rejects "
            "protocol-relative //, /\\ and \\ prefixes.",
            "safeFrameSrc": "News trims, rejects protocol-relative prefixes, and calls "
            "hasAllowedScheme directly; pagebuilder delegates to isSafeImageSrc.",
        },
    ),
)
