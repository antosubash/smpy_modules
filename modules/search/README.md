# simple_module_search

Unified full-text and optional hybrid semantic search index for SimpleModule applications.

`simple_module_search` owns a single tenant-scoped index (`search_documents`, `search_outbox`, `search_embeddings`) with **zero required sibling dependencies**. Sibling modules register themselves through the inversion-of-control `SearchSource` contract in `sm_search.contracts` and enqueue durable outbox events on content mutations.

## Install

```bash
uv add simple_module_search
```

Optional extras:

```bash
# Optional hybrid semantic ranking via simple_module_ai embeddings
uv add "simple_module_search[ai]"

# Optional workspace assistant search tool via simple_module_chat
uv add "simple_module_search[chat]"
```

Run database migrations after installing:

```bash
make migrate
```

## Usage

### Registering a `SearchSource`

Implement `register_search_sources(app)` on your `ModuleBase` subclass (or expose a factory via the `[project.entry-points."simple_module_search.sources"]` entry point) so both web startup and standalone Celery workers discover the source automatically:

```python
from sm_search.contracts import SearchDocument, SearchSource, register_search_source

class NewsModule(ModuleBase):
    def register_search_sources(self, app) -> None:
        register_search_source(
            app,
            SearchSource(
                id="articles",
                label="Articles",
                label_key="news.menu.articles",
                searchable_fields=("title", "summary", "body"),
                filterable_fields=("locale", "category"),
                sortable_fields=("relevance", "sort_date", "title"),
                read_permissions=("news.view",),
                draft_permissions=("news.edit",),
                iter_documents=iter_articles,
                get_document=get_article_docs,
            ),
        )
```

For web-only or test wiring, you can also call `register_search_source(app, source)` directly during `on_startup` (startup-order independent).

### Enqueuing Outbox Updates

Call `enqueue_upsert` or `enqueue_delete` inside your write transaction:

```python
from sm_search.contracts import enqueue_delete, enqueue_upsert

await enqueue_upsert(db, tenant_id, "articles", str(article.id))
await enqueue_delete(db, tenant_id, "articles", str(article.id))
```

### CLI

Manage indexing from the command line:

```bash
smpy search import [--source <id>] [--tenant <id>] [--embeddings]
smpy search flush [--source <id>] [--tenant <id>]
smpy search status
smpy search pause
smpy search resume
```
