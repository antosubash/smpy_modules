"""Seal Stripe secrets on supported settings writes, without changing held values."""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, PlainSerializer

from sm_billing.core import crypto

SealedSecret = Annotated[
    str | None,
    AfterValidator(lambda value: value or ""),
    PlainSerializer(crypto.sealed.seal, return_type=str),
]
"""Nullable string selects the framework's JSON validated-dump storage path.

Legacy ``string`` rows still hydrate. A nullable clear reads as ``""``; a new
nonempty plaintext write stores ``enc:v2:`` under the running app's secret.
"""
