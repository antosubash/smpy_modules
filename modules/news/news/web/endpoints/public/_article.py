"""The public article viewer.

News owns the address *and* the rendering now. It used to own only the address:
the route resolved a slug and handed off to pagebuilder's viewer, because the
body was a page in that module and duplicating the viewer would have meant
duplicating its ETag, cache, CSP, canonical, ``hreflang`` and redirect handling.

That trade is gone with the sidecar. The body is a column here, so this is the
one place that can serve it — and everything the old hand-off preserved is
below, over this module's own rows.

One router per content locale, mounted at ``/news/{slug}`` for the site's
default language and ``/{locale}/news/{slug}`` for every other, mirroring how
pagebuilder addresses pages. A slug identifies an article only within one
language, so the locale is a parameter of every lookup here rather than
something inferred later.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from simple_module_db import get_db
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from sqlalchemy.ext.asyncio import AsyncSession

from news.content import redirects, service
from news.content.articles import ArticlesService
from news.core import locales, tenancy
from news.core.safe_url import canonical_or_none
from news.core.settings import active, public_article_path
from news.core.tenancy import bind_public_viewer
from news.integrations.pagebuilder import public_layout_props
from news.web.endpoints.public._not_found import not_found
from news.web.endpoints.public._render import render_article
from news.web.endpoints.public._urls import (
    apply_cache,
    etag_for,
    public_base_url,
    signed_in,
    viewer_key,
)


async def alternates(db: AsyncSession, base: str, group: str | None) -> list[dict[str, str]]:
    """``hreflang`` entries for every *published* article in the group.

    Only published ones — ``list_articles`` without ``include_drafts`` is
    exactly that rule: advertising a draft translation points a crawler at a 404
    and offers a reader a language switch that dead-ends.

    Read through the ordinary listing rather than a query of its own, so the
    address advertised here is the same string the admin list and the feed show.
    ``ArticleRead.url`` is built from ``public_article_path``, language prefix
    and all, and a second way of assembling it is a second chance to disagree.

    Omitted entirely when the group has one published member, which is every
    article on a monolingual site — a lone ``hreflang`` pointing at the document
    itself says nothing and is noise in the head of every page.

    A site with one content locale is answered without asking the database at
    all. It cannot have a second member, and this runs on every public article
    render: a query per page view to reach a guaranteed empty list is the kind
    of cost a monolingual host should not pay for a feature it does not use.
    """
    languages = locales.supported()
    if not group or len(languages) < 2:
        return []
    siblings, _ = await service.list_articles(
        db,
        # One per language and no more; a group cannot hold two of the same.
        limit=len(languages),
        group=group,
        with_total=False,
    )
    if len(siblings) < 2:
        return []
    entries = [{"locale": item.locale, "url": f"{base}{item.url}"} for item in siblings]
    # x-default names the version to serve someone whose language nobody
    # matched. The site's own default is the only defensible answer.
    default = next((e for e in entries if locales.is_default(e["locale"])), None)
    if default is not None:
        entries.append({"locale": "x-default", "url": default["url"]})
    return entries


def article_router(locale: str) -> APIRouter:
    """The article viewer for one language.

    A router per locale rather than a ``/{locale}`` path parameter, for the same
    reason pagebuilder does it: a parameter matches *any* first segment, and the
    public-route registry exempts by string prefix — so the exemption would have
    to be widened to something that no longer describes what is public.
    """
    router = APIRouter()

    @router.api_route("/{slug}", methods=["GET", "HEAD"], response_model=None)
    async def public_article(
        slug: str,
        request: Request,
        inertia: InertiaDep,
        db: AsyncSession = Depends(get_db),
        # The router-level binder, repeated to read its value: FastAPI caches a
        # dependency per request, so it runs (and binds) once.
        tenant: str | None = Depends(bind_public_viewer),
    ) -> Response:
        """One published article, with everything a public URL needs.

        A draft, a trashed article, one scheduled but not yet live and a slug
        that was never an article all answer the same 404 — the site's own,
        see ``_not_found`` (#248). A distinguishable "exists but is not
        published" would answer exactly the question the 404 is there to
        refuse. A request that resolved no tenant gets it too, without a lookup.
        """
        if tenant is None:
            return await not_found(request, inertia, db, locale=locale, tenant=None)
        settings = active()
        article = await ArticlesService(db).get_by_slug_published(slug, locale)
        if article is None or article.published_data is None:
            # Before giving up: renaming an article records a redirect, and the
            # old address has to honour it or a rename silently breaks every
            # link already published.
            #
            # Within this language, and only this one: an old German address
            # forwarding to the English article would answer the question
            # "where did my page go" with someone else's article.
            moved = await redirects.resolve(db, slug, locale)
            if moved is not None:
                # A 301 is cacheable by default, and the redirect table is per
                # tenant: key it on whatever picks the tenant, like the page.
                return tenancy.vary_on_tenant(
                    RedirectResponse(public_article_path(moved, locale), status_code=301),
                    request,
                )
            return await not_found(request, inertia, db, locale=locale, tenant=tenant)

        variant = "inertia" if request.headers.get("x-inertia") else "html"
        base = public_base_url(request, settings)
        layout = await public_layout_props(request, db, locale=locale, tenant_id=tenant)
        # Chrome and flagged nav pages change independently of the article.
        frame_key = json.dumps(layout, sort_keys=True) if layout else ""
        # Relative share images follow this origin even with a syndicated canonical.
        etag = etag_for(
            article.id or 0,
            article.updated_at,
            f"{variant}:{base}",
            viewer_key(request) + frame_key,
        )
        # A signed-in copy is never kept, so it gets no validator and no 304.
        reader_signed_in = signed_in(request)

        def apply_headers(response: Response) -> Response:
            if not reader_signed_in:
                response.headers["ETag"] = etag
            # Two representations and many viewers per URL; see `etag_for` (#94).
            apply_cache(response, request, settings, per_viewer=True)
            # Which language was served, for caches and for anything reading
            # the response without parsing the body.
            response.headers["Content-Language"] = locale
            # Not on a 304: the browser merges it into the cached response, whose
            # scripts carry the nonce of the policy they were served with (#322).
            if settings.public_csp.strip() and response.status_code != 304:
                response.headers["Content-Security-Policy"] = settings.public_csp
            return response

        if not reader_signed_in and request.headers.get("if-none-match") == etag:
            return apply_headers(Response(status_code=304))

        canonical = canonical_or_none(article.canonical_url) or (
            f"{base}{public_article_path(slug, locale)}"
        )
        siblings = await alternates(db, base, article.translation_group)
        # Everything from here is shared with the authenticated preview — see
        # `_render`. The one thing that is not shared is the argument below:
        # this route serves the published snapshot, never the draft, which is
        # the whole point of keeping two columns.
        return apply_headers(
            await render_article(
                inertia,
                base=base,
                article=article,
                data=article.published_data,
                locale=locale,
                settings=settings,
                canonical=canonical,
                alternates=siblings,
                index_in_search=article.index_in_search,
                layout=layout,
            )
        )

    return router


def default_locale_alias_router(prefix: str) -> APIRouter:
    """``/{default}/news/{slug}`` → ``/news/{slug}``, permanently.

    The default language serves unprefixed so existing links keep working, but
    anyone who has seen ``/de/news/x`` will reasonably try ``/en/news/x``, and so
    will anything that builds URLs by pasting a locale in front. Serving the
    article at both would put one document at two addresses; 404ing would be
    correct and useless. A 301 is the third option and the only good one.

    Bound like every public router although it reads no rows: it costs nothing,
    and the route guard then needs no exception a later edit could outgrow. A
    request that resolved no tenant gets the article viewer's 404, not a 301.
    """
    router = APIRouter(dependencies=[Depends(bind_public_viewer)])

    @router.api_route("/{slug}", methods=["GET", "HEAD"], response_model=None)
    async def redirect_to_unprefixed(
        slug: str,
        request: Request,
        inertia: InertiaDep,
        db: AsyncSession = Depends(get_db),
        tenant: str | None = Depends(bind_public_viewer),
    ) -> Response:
        if tenant is None:
            # The same layout-less 404 as `/news/x` without a tenant (#248).
            return await not_found(request, inertia, db, locale=locales.default(), tenant=None)
        return RedirectResponse(f"{prefix.rstrip('/')}/{slug}", status_code=301)

    return router
