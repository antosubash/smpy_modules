# smpy_pagebuilder_remote

Curated remote CLI commands for `simple_module_pagebuilder`, mounted onto
`simple_module_remote` via the `simple_module_remote.commands` entry point.

This package depends only on `simple-module-remote` and the Python standard
library. It never imports server-side modules (`pagebuilder`, `fastapi`,
`sqlmodel`, or `simple_module_core`).

## Install

```bash
uv add smpy_pagebuilder_remote
```

Enable the provider in your remote CLI's `defaults.toml`:

```toml
[curated]
providers = ["pagebuilder"]
```

## Usage

Once allowlisted and authenticated against a host that runs PageBuilder, the
following commands are mounted under the `page-builder` group:

```bash
# List pages (supports --status, --locale, --search, --limit, --offset, -o/--output, -q)
<cli> page-builder pages list --status draft

# Pull a page's draft JSON to a local file (or "-" for stdout)
<cli> page-builder pages pull about --out about.json

# Diff and push a local draft JSON file back to the server
<cli> page-builder pages push about.json --dry-run
<cli> page-builder pages push about.json --yes

# Publish a page by slug
<cli> page-builder pages publish about --note "Launch copy" --yes

# Upload a media file (with optional folder and metadata)
<cli> page-builder media upload hero.png --folder heroes --alt-text "Hero banner" --yes
```

Raw generated OpenAPI commands remain available under `<cli> raw page-builder`.
