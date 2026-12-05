"""Email delivery: the ``notifications_delivery`` outbox and the worker that drains it.

``kick`` enqueues the deliver task on commit; ``claim`` takes due rows with an
attempt bump; ``send`` resolves addresses through a :mod:`runtime` and mails
them; ``tick`` runs that per tenant; ``message`` renders the emails.
"""

from __future__ import annotations
