"""Delivery fixtures."""

from __future__ import annotations

import pytest
from simple_module_core.mailer.mail import install_mail_sender


@pytest.fixture
def sender():
    """Install a sender for one test and always take it away again."""

    def install(s):
        install_mail_sender(s)
        return s

    yield install
    install_mail_sender(None)
