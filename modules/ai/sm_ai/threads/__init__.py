"""Server-side AI thread store, serialization, and retention."""

from __future__ import annotations

from sm_ai.threads.protocol import (
    THREAD_STATUS_AWAITING_APPROVAL,
    THREAD_STATUS_IDLE,
    THREAD_STATUS_RUNNING,
    MessageRecord,
    PendingApproval,
    PendingToolCall,
    ThreadBusyError,
    ThreadNotFoundError,
    ThreadRecord,
    ThreadStatus,
    ThreadStore,
)
from sm_ai.threads.retention import purge_expired_threads, purge_expired_threads_all_tenants
from sm_ai.threads.serialization import IMAGE_OMITTED_KIND, deserialize_messages, serialize_messages
from sm_ai.threads.store import SqlModelThreadStore

__all__ = [
    "IMAGE_OMITTED_KIND",
    "THREAD_STATUS_AWAITING_APPROVAL",
    "THREAD_STATUS_IDLE",
    "THREAD_STATUS_RUNNING",
    "MessageRecord",
    "PendingApproval",
    "PendingToolCall",
    "SqlModelThreadStore",
    "ThreadBusyError",
    "ThreadNotFoundError",
    "ThreadRecord",
    "ThreadStatus",
    "ThreadStore",
    "deserialize_messages",
    "purge_expired_threads",
    "purge_expired_threads_all_tenants",
    "serialize_messages",
]
