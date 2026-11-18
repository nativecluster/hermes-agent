"""Hermes as NativeCluster runs it (harness.Hermes), one for each test that asks."""

import pytest

from .harness import Hermes


@pytest.fixture
def start_hermes(tmp_path):
    started = []

    def start(configure=None, env=None):
        h = Hermes(tmp_path / f"h{len(started)}", configure=configure, env=env)
        started.append(h)
        return h.start()

    yield start
    for h in started:
        h.stop()
