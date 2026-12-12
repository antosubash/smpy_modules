"""Localized title and body formatting for Images notifications."""

from __future__ import annotations

from sm_images.core.notifications.runtime import (
    KIND_PROCESSING_FAILED,
    KIND_PROCESSING_FINISHED,
    localized_text,
    plural_text,
)

__all__ = [
    "format_collection_batch",
    "format_import_terminal",
    "format_regroup_terminal",
]


def format_collection_batch(
    name: str, total: int, failed: int, *, locale: str
) -> tuple[str, str, str]:
    if failed > 0:
        return (
            KIND_PROCESSING_FAILED,
            localized_text("notifications", "proc_failed_title", locale=locale, name=name),
            localized_text(
                "notifications",
                "proc_failed_body",
                locale=locale,
                failed=plural_text(failed, "image_one", "image_other", locale=locale),
                total=total,
            ),
        )
    body_key = "proc_finished_body_one" if total == 1 else "proc_finished_body_other"
    return (
        KIND_PROCESSING_FINISHED,
        localized_text("notifications", "proc_finished_title", locale=locale, name=name),
        localized_text("notifications", body_key, locale=locale, count=total),
    )


def format_import_terminal(
    name: str,
    *,
    completed: bool,
    done_n: int,
    dup_n: int,
    fail_n: int,
    error_code: str | None,
    locale: str,
) -> tuple[str, str, str, str]:
    """Return ``(kind, suffix, title, body)`` for an import completion or failure."""
    done_txt = plural_text(done_n, "image_one", "image_other", locale=locale)
    if not completed:
        title = localized_text("notifications", "import_failed_title", locale=locale, name=name)
        body = (
            localized_text(
                "notifications", "import_failed_body_code", locale=locale, code=error_code
            )
            if error_code
            else localized_text("notifications", "import_failed_body", locale=locale)
        )
        return KIND_PROCESSING_FAILED, "failed", title, body
    if fail_n > 0:
        title = localized_text("notifications", "import_errors_title", locale=locale, name=name)
        body = localized_text(
            "notifications",
            "import_errors_body",
            locale=locale,
            imported=done_txt,
            failed=fail_n,
        )
        return KIND_PROCESSING_FAILED, "completed", title, body
    title = localized_text("notifications", "import_finished_title", locale=locale, name=name)
    parts = [
        localized_text("notifications", "import_finished_body", locale=locale, imported=done_txt)
    ]
    if dup_n > 0:
        dup_txt = plural_text(dup_n, "duplicate_one", "duplicate_other", locale=locale)
        parts.append(
            localized_text(
                "notifications", "import_duplicates_skipped", locale=locale, duplicates=dup_txt
            )
        )
    return KIND_PROCESSING_FINISHED, "completed", title, " ".join(parts)


def format_regroup_terminal(
    name: str,
    *,
    completed: bool,
    dry_run: bool,
    scanned: int,
    assigned: int,
    error_code: str | None,
    locale: str,
) -> tuple[str, str, str]:
    """Return ``(kind, title, body)`` for a regroup completion, preview, or failure."""
    if not completed:
        title = localized_text("notifications", "regroup_failed_title", locale=locale, name=name)
        body = (
            localized_text(
                "notifications", "regroup_failed_body_code", locale=locale, code=error_code
            )
            if error_code
            else localized_text("notifications", "regroup_failed_body", locale=locale)
        )
        return KIND_PROCESSING_FAILED, title, body
    scanned_txt = plural_text(scanned, "image_one", "image_other", locale=locale)
    title_key = "regroup_preview_title" if dry_run else "regroup_finished_title"
    body_key = "regroup_preview_body" if dry_run else "regroup_finished_body"
    title = localized_text("notifications", title_key, locale=locale, name=name)
    body = localized_text(
        "notifications", body_key, locale=locale, scanned=scanned_txt, assigned=assigned
    )
    return KIND_PROCESSING_FINISHED, title, body
