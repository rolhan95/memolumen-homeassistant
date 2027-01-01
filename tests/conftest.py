"""Gemeinsame Vorbereitung der Tests."""

from __future__ import annotations

import logging

import pytest

from .frame import FakeFrame


@pytest.fixture(autouse=True)
def _integration(enable_custom_integrations, socket_enabled, caplog):
    """Eigene Integration laden, lokale Verbindungen erlauben, alle Protokollstufen mitlesen."""
    caplog.set_level(logging.DEBUG, logger="custom_components.memolumen")


@pytest.fixture
async def start(_integration):
    """Weitere Rahmen starten; sie enden mit dem Test."""
    running: list[FakeFrame] = []

    async def _start(frame: FakeFrame) -> FakeFrame:
        await frame.start()
        running.append(frame)
        return frame

    yield _start
    for frame in running:
        await frame.stop()


@pytest.fixture
async def frame(_integration):
    fake = FakeFrame()
    await fake.start()
    yield fake
    await fake.stop()
