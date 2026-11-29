"""Where an asset is actually used.

An asset is referenced by URL inside a page's block JSON, not by a foreign key,
so "is this in use" is a text question rather than a relational one. That is a
consequence of the block editor storing arbitrary props: a picture can be a
hero's background, an image block's src, or a URL someone typed into a rich-text
field, and no schema anticipates all three.

The answer matters because deleting an asset in use does not fail loudly — the
row goes, the file goes, and the pages that referenced it start serving a broken
image that nobody notices until someone looks.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from simple_module_db import tenant_context
from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pagebuilder.media.usage_registry import MediaUsageRef, MediaUsageRegistry
from pagebuilder.models import NOT_TRASHED, Page


@dataclass(frozen=True)
class Usage:
    """One page that references the asset."""

    page_id: int
    title: str
    slug: str
    status: str
    #: True when only the draft references it — the published page does not yet.
    draft_only: bool


def like_literal(value: str) -> str:
    """Escape LIKE's wildcards so ``value`` is matched literally.

    Same rule as ``list_pages`` and ``board._search_filter``. It matters more
    here than in a search box: an uploaded filename almost always contains
    ``_``, which LIKE reads as "any single character", so ``hero_1.png`` would
    also match ``heroX1.png`` — and this query decides whether an asset is safe
    to delete. The failure is a spurious refusal, never a missed reference: a
    stray wildcard can only widen the match.
    """
    return value.translate(str.maketrans({"%": r"\%", "_": r"\_", "\\": "\\\\"}))


def _references(column, needle: str):
    """A LIKE against the block JSON cast to text.

    Evaluated in the database. Loading every page's blocks to scan them in
    Python is what made listings scale with content size rather than row count,
    and this question gets asked from the media library.

    The cast is explicit because SQLAlchemy compiles an untyped ``func.cast`` to
    NullType and the whole statement fails at compile time.
    """
    return cast(column, Text).like(f"%{like_literal(needle)}%", escape="\\")


async def find(
    db: AsyncSession, url: str | Sequence[str], *, limit: int = 20
) -> tuple[list[Usage], int]:
    """Pages referencing ``url`` (or any of several). Returns (first ``limit``, total).

    Several because one asset has two live URLs since #38: the per-tenant one
    it is served at now, and the flat one content stored before still carries.

    Matching is on the URL rather than the filename: a filename like ``2.jpg``
    would match half the library by substring, while the URL is unique to the
    asset.

    Trashed pages do not count. They are invisible and offline, so an asset used
    only by one is, for the purposes of "can I delete this", unused — and
    blocking on a page nobody can see would be impossible to act on.
    """
    urls = [u for u in ([url] if isinstance(url, str) else url) if u]
    if not urls:
        return [], 0

    matches = or_(
        *(_references(Page.draft_data, u) for u in urls),
        *(_references(Page.published_data, u) for u in urls),
    )
    base = select(Page).where(NOT_TRASHED, matches)

    total = int(await db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = (await db.execute(base.order_by(Page.id.desc()).limit(limit))).scalars().all()

    usages = []
    for page in rows:
        published = str(page.published_data) if page.published_data else ""
        in_published = any(u in published for u in urls)
        usages.append(
            Usage(
                page_id=page.id or 0,
                title=page.title,
                slug=page.slug,
                status=page.status.value,
                # Worth distinguishing: an asset referenced only by an unsaved
                # draft is a weaker claim than one that is live on the site.
                draft_only=not in_published,
            )
        )
    return usages, total


async def find_external(
    db: AsyncSession,
    urls: Sequence[str],
    *,
    registry: MediaUsageRegistry | None,
    tenant_id: str,
    limit: int = 20,
    permissions: frozenset[str] | None = None,
) -> tuple[list[MediaUsageRef], int]:
    """Query every registered sibling checker for references to ``urls`` in ``tenant_id``."""
    clean_urls = [u for u in urls if u]
    if not clean_urls or registry is None or not tenant_id:
        return [], 0

    refs: list[MediaUsageRef] = []
    total = 0
    for checker in registry.all():
        remaining = max(0, limit - len(refs))
        with tenant_context(tenant_id):
            found, count = await checker.find_usages(
                db,
                clean_urls,
                tenant_id=tenant_id,
                limit=remaining,
                permissions=permissions,
            )
        total += count
        if remaining > 0:
            refs.extend(found[:remaining])
    return refs, total
