"""Block-level diffing for PageBuilder Puck draft documents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = ["DraftDiff", "compute_draft_diff", "format_draft_diff"]


@dataclass(frozen=True)
class BlockChange:
    """One block-level difference in ``draft_data['content']``."""

    kind: str  # "added", "removed", "changed"
    label: str
    changed_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class DraftDiff:
    """Structured summary of differences between remote and local drafts."""

    title_change: tuple[str, str] | None
    block_changes: tuple[BlockChange, ...]
    reordered: bool
    root_changed: bool
    zones_changed: bool

    @property
    def has_changes(self) -> bool:
        return bool(
            self.title_change is not None
            or self.block_changes
            or self.reordered
            or self.root_changed
            or self.zones_changed
        )


def _block_key(block: Any, index: int) -> tuple[str, str]:
    if not isinstance(block, dict):
        return (f"idx:{index}", f"item[{index}]")
    block_type = str(block.get("type") or "Unknown")
    props = block.get("props")
    block_id = props.get("id") if isinstance(props, dict) else None
    if isinstance(block_id, str) and block_id:
        return (f"id:{block_id}", f"{block_type} ({block_id})")
    return (f"idx:{index}:{block_type}", f"{block_type}[{index}]")


def _changed_prop_keys(before: Any, after: Any) -> tuple[str, ...]:
    if not isinstance(before, dict) or not isinstance(after, dict):
        return ()
    before_props = before.get("props")
    after_props = after.get("props")
    if not isinstance(before_props, dict) or not isinstance(after_props, dict):
        return ("props",) if before_props != after_props else ()
    keys = sorted(set(before_props) | set(after_props))
    changed = [k for k in keys if before_props.get(k) != after_props.get(k)]
    if before.get("type") != after.get("type"):
        changed.insert(0, "type")
    return tuple(changed)


def compute_draft_diff(
    remote_draft: dict[str, Any],
    local_draft: dict[str, Any],
    *,
    remote_title: str | None = None,
    local_title: str | None = None,
) -> DraftDiff:
    """Compute a block-level diff between ``remote_draft`` and ``local_draft``."""
    title_change: tuple[str, str] | None = None
    if local_title is not None and remote_title is not None and local_title != remote_title:
        title_change = (remote_title, local_title)

    remote_blocks = remote_draft.get("content")
    local_blocks = local_draft.get("content")
    r_list = remote_blocks if isinstance(remote_blocks, list) else []
    l_list = local_blocks if isinstance(local_blocks, list) else []

    remote_entries = [(*_block_key(b, i), b) for i, b in enumerate(r_list)]
    local_entries = [(*_block_key(b, i), b) for i, b in enumerate(l_list)]

    remote_by_key = {k: (label, blk) for k, label, blk in remote_entries}
    local_by_key = {k: (label, blk) for k, label, blk in local_entries}

    changes: list[BlockChange] = []
    for k, label, _blk in remote_entries:
        if k not in local_by_key:
            changes.append(BlockChange("removed", label))

    for k, label, l_blk in local_entries:
        if k not in remote_by_key:
            changes.append(BlockChange("added", label))
        else:
            _r_label, r_blk = remote_by_key[k]
            if r_blk != l_blk:
                changes.append(BlockChange("changed", label, _changed_prop_keys(r_blk, l_blk)))

    shared_remote = [k for k, _, _ in remote_entries if k in local_by_key]
    shared_local = [k for k, _, _ in local_entries if k in remote_by_key]
    reordered = shared_remote != shared_local

    root_changed = remote_draft.get("root") != local_draft.get("root")
    zones_changed = remote_draft.get("zones") != local_draft.get("zones")

    return DraftDiff(
        title_change=title_change,
        block_changes=tuple(changes),
        reordered=reordered,
        root_changed=root_changed,
        zones_changed=zones_changed,
    )


def format_draft_diff(diff: DraftDiff) -> list[str]:
    """Render ``diff`` as human-readable lines."""
    if not diff.has_changes:
        return ["No changes."]
    lines: list[str] = []
    if diff.title_change is not None:
        old_title, new_title = diff.title_change
        lines.append(f"~ title: {old_title!r} -> {new_title!r}")
    for change in diff.block_changes:
        if change.kind == "added":
            lines.append(f"+ block {change.label}")
        elif change.kind == "removed":
            lines.append(f"- block {change.label}")
        else:
            suffix = f" ({', '.join(change.changed_keys)})" if change.changed_keys else ""
            lines.append(f"~ block {change.label}{suffix}")
    if diff.reordered:
        lines.append("~ blocks reordered")
    if diff.root_changed:
        lines.append("~ root props changed")
    if diff.zones_changed:
        lines.append("~ zones changed")
    return lines
