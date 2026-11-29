"""Curated ``media`` commands for PageBuilder (upload)."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

import click
import httpx
from simple_module_remote.commands.runtime import CliError
from simple_module_remote.curated.provider import (
    CuratedContext,
    mutation_options,
    output_options,
    safe_segment,
)
from simple_module_remote.generate.emit import ERROR_BODY_CHARS, print_error, say, say_server
from simple_module_remote.http.errors import ApiError, UnsafePathError, exit_code_for, is_success
from simple_module_remote.output.reasons import os_reason

__all__ = ["register_media"]

_UPLOADS_PATH = "/api/pagebuilder/uploads"


def _send_upload(
    click_ctx: click.Context,
    run_ctx: Any,
    client: Any,
    path: Path,
    mime_type: str,
    folder: str | None,
) -> dict[str, Any]:
    form_data = {"folder": folder} if folder is not None else None
    try:
        with path.open("rb") as handle:
            response = client.request(
                "POST",
                _UPLOADS_PATH,
                files={"file": (path.name, handle, mime_type)},
                data=form_data,
            )
    except OSError as exc:
        raise CliError(f"cannot read {path}: {os_reason(exc)}") from None
    except UnsafePathError as exc:
        raise click.UsageError(str(exc)) from None
    except ApiError as exc:
        say(run_ctx, f"error: {exc.message}")
        if exc.body_text.strip():
            say_server(run_ctx, exc.body_text, limit=ERROR_BODY_CHARS)
        click_ctx.exit(exit_code_for(exc.status))
    except httpx.HTTPError as exc:
        say(run_ctx, f"error: response failed: {type(exc).__name__}")
        click_ctx.exit(exit_code_for(0))

    if not is_success(response.status_code):
        print_error(run_ctx, response)
        click_ctx.exit(exit_code_for(response.status_code))
    try:
        payload = response.json()
    except ValueError:
        say(run_ctx, "error: response is not JSON")
        click_ctx.exit(exit_code_for(response.status_code))
    if not isinstance(payload, dict):
        raise CliError(f"unexpected response from {_UPLOADS_PATH}")
    return payload


def register_media(parent: click.Group, cctx: CuratedContext) -> None:
    """Attach the ``media`` command subgroup to ``parent``."""

    @parent.group("media", help="Manage PageBuilder media assets.")
    def media_group() -> None:
        pass

    @media_group.command("upload", help="Upload a media file to PageBuilder.")
    @click.argument("file")
    @click.option("--folder", default=None, help="Target media library folder.")
    @click.option("--alt-text", default=None, help="Alternative text for the uploaded asset.")
    @click.option("--caption", default=None, help="Caption for the uploaded asset.")
    @click.option("--credit", default=None, help="Attribution or credit for the uploaded asset.")
    @mutation_options
    @output_options
    @click.pass_context
    def upload_media(
        ctx: click.Context,
        file: str,
        folder: str | None,
        alt_text: str | None,
        caption: str | None,
        credit: str | None,
        **kw: Any,
    ) -> None:
        path = Path(file)
        if not path.is_file():
            raise CliError(f"file not found: {file}")

        mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        metadata: dict[str, str] = {}
        if alt_text is not None:
            metadata["alt_text"] = alt_text
        if caption is not None:
            metadata["caption"] = caption
        if credit is not None:
            metadata["credit"] = credit

        run_ctx = cctx.run_context()
        if kw["dry_run"]:
            preview: dict[str, Any] = {"file": path.name, "content_type": mime_type}
            if folder is not None:
                preview["folder"] = folder
            if metadata:
                preview["metadata"] = metadata
            cctx.dry_run_line(run_ctx, "POST", _UPLOADS_PATH, json_body=preview)
            return

        with cctx.open_client(run_ctx) as client:
            cctx.confirm(run_ctx, method="POST", path=_UPLOADS_PATH, yes=kw["yes"], mutation=True)
            cctx.banner(run_ctx)
            asset = _send_upload(ctx, run_ctx, client, path, mime_type, folder)
            if metadata:
                raw_id = asset.get("id")
                if raw_id is None:
                    raise CliError("upload response did not include an asset 'id'")
                asset_id = safe_segment(str(raw_id), "asset id")
                detail = cctx.send(
                    ctx, run_ctx, client, "PUT", f"{_UPLOADS_PATH}/{asset_id}", json_body=metadata
                )
                if isinstance(detail, dict) and isinstance(detail.get("asset"), dict):
                    asset = detail["asset"]

        cctx.render(
            ctx,
            run_ctx,
            asset,
            output=kw.get("output"),
            columns=kw.get("columns"),
            quiet=bool(kw.get("quiet")),
        )
