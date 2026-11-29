"""The example ships no root secret; Users derives its token keys from that root."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from simple_module_core.settings.dotenv import parse_dotenv

ROOT = Path(__file__).resolve().parents[2]
SECRETS = ("SM_SECRET_KEY",)


@pytest.mark.parametrize("key", SECRETS)
def test_the_example_sets_no_secret(key: str) -> None:
    assert key not in parse_dotenv(ROOT / ".env.example")


def test_make_env_generates_every_secret() -> None:
    makefile = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^env:\n((?:\t.*\n)+)", makefile, re.M)
    assert recipe, "Makefile has no env target"
    for key in SECRETS:
        assert f"'{key}'" in recipe.group(1), f"make env does not generate {key}"


def test_make_env_does_not_generate_removed_user_token_secrets() -> None:
    makefile = (ROOT / "Makefile").read_text()
    assert "SM_USERS_RESET_PASSWORD_TOKEN_SECRET" not in makefile
    assert "SM_USERS_VERIFICATION_TOKEN_SECRET" not in makefile
