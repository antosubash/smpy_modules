"""One article row, turned into the document it renders as.

Two routes render an article, and they must render it identically: the public
viewer, which serves ``published_data`` to a reader, and the authenticated
preview, which serves ``draft_data`` to whoever is deciding whether to publish
it. A preview that looked different from the real thing would be worth nothing
to the reviewer relying on it — and the Inertia props, the ``<Head>`` tags and
the server-rendered head are three separate places the two could have drifted
apart. So neither route builds them; this does.

It lives under ``public/`` even though the preview is emphatically not public.
What it builds *is* the reader's document, and the preview borrows it on
purpose rather than owning a second version of it. What the preview does not
borrow is the *rule* about which rows may be served — that stays in
``_article``, where the 404 for anything unpublished belongs.
"""

from __future__ import annotations

from typing import Any

from fastapi import Response
from simple_module_hosting.frontend.inertia_deps import InertiaDep

from news.content.authors import slug_for as author_slug
from news.core import constants
from news.core.safe_url import image_or_none
from news.core.settings import NewsSettings, public_author_path, public_feed_path
from news.models import ArticleStatus, NewsArticle
from news.web.endpoints.public import _head, _head_pages
from news.web.endpoints.public._lang import set_html_lang


async def render_article(
    inertia: InertiaDep,
    *,
    base: str,
    article: NewsArticle,
    data: dict[str, Any],
    locale: str,
    settings: NewsSettings,
    canonical: str | None = None,
    alternates: list[dict[str, str]] | None = None,
    index_in_search: bool = True,
    preview: dict[str, Any] | None = None,
    layout: dict[str, Any] | None = None,
) -> Response:
    """Render ``data`` as this article, through the reader's own screen.

    ``data`` rather than ``article.published_data`` because the body is the one
    thing the two callers disagree about, and it is the whole disagreement: the
    viewer passes the published snapshot, the preview passes the draft. Every
    other prop is read off the row, so the byline, the category and the display
    date a reviewer sees are the ones a reader would.

    ``canonical`` and ``alternates`` default to nothing, which is the preview's
    case: a permission-gated URL should claim to be the canonical version of
    nothing and should advertise no translations, because none of the addresses
    it could name are addresses it is reachable at.

    ``index_in_search`` is a parameter rather than ``article.index_in_search``
    for the same reason — the preview forces it False regardless of what the
    article says, which is what puts ``noindex`` in both heads.
    """
    published_at = article.published_at.isoformat() if article.published_at is not None else None
    # The byline's archive, where it has one. It was a dead end before: rendered
    # on the page and emitted as ``article:author``, with nowhere for a reader
    # who liked the writer to go, while a category and a tag each had a page.
    #
    # ``None`` for a byline that slugs to nothing — a name in a script that does
    # not transliterate — and the viewer then renders it as plain text. An
    # address that cannot name this author is worse than no address; see
    # :mod:`news.content.authors`.
    #
    # Also ``None`` when *this* article is not itself listed
    # (``news.content.authors._LISTED``'s own predicate, minus the parts this row
    # already satisfies by construction). This function has no database
    # session to ask "does the byline have some OTHER listed article", so it
    # answers the cheaper, safe half of that question: if this article proves
    # the author has at least one listed piece, link; otherwise say nothing
    # rather than link to an archive that resolves to an empty page titled
    # with the raw slug. An author whose *other* work is listed still gets a
    # working link from that other article.
    listed = article.status == ArticleStatus.PUBLISHED and article.show_in_feed
    byline_slug = author_slug(article.author) if listed else ""
    image = image_or_none(article.og_image)
    if image and image.startswith("/"):
        image = f"{base}{image}"
    head = {
        "title": article.title,
        "description": article.meta_description or None,
        "canonical": canonical,
        "image": image,
        "site_name": settings.site_name or None,
        "twitter_handle": settings.twitter_handle or None,
        "published_at": published_at,
        "author": article.author or None,
        "section": article.category or None,
        "index_in_search": index_in_search,
        "json_ld": article.json_ld or None,
        "locale": locale,
        "alternates": alternates,
        "feed_url": f"{base}{public_feed_path(locale)}" if preview is None else None,
    }
    props: dict[str, Any] = {
        "head": head,
        "title": article.title,
        # Which article this is, for the blocks in its own body that need to
        # know. `Related` is the one: a "read next" list that includes the
        # article you are reading is visibly broken, and the slug is the only
        # thing that identifies it inside the block document.
        "slug": article.slug,
        "translation_group": article.translation_group,
        "data": data,
        "meta_description": article.meta_description,
        "og_image": image,
        "canonical_url": canonical,
        "og_url": canonical,
        "index_in_search": index_in_search,
        "json_ld": article.json_ld,
        "site_name": settings.site_name or None,
        "twitter_handle": settings.twitter_handle or None,
        "category": article.category,
        "author": article.author,
        "author_url": public_author_path(byline_slug, locale) if byline_slug else None,
        "published_at": published_at,
        "locale": locale,
        "alternates": alternates or [],
        **(layout or {}),
    }
    if preview is not None:
        # Absent entirely on the public route rather than sent as null: this
        # prop is what makes the banner appear, and a reader's page should not
        # carry even an empty version of it.
        props["preview"] = preview

    rendered = await inertia.render(constants._PAGE_PUBLIC_ARTICLE, props)

    # The same tags `PublicArticle` renders through Inertia's `<Head>`, written
    # into the document server-side — see `_head` for why both are needed.
    return _head.inject(
        set_html_lang(rendered, locale),
        _head_pages.article_head(**head),
    )
