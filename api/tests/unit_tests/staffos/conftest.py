"""Fixtures shared by the enterprise unit tests."""

from collections.abc import Callable
from typing import Any

import pytest

from configs import dify_config


@pytest.fixture
def config_overrides(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Set enterprise settings on `dify_config` for the duration of one test.

    The settings under test are read straight off `dify_config` at call time rather than passed
    in, so a test that wants a different value has to write it onto the singleton. Going through
    `monkeypatch` is what puts it back afterwards -- assigning directly leaks the value into
    every test that runs later in the same process.
    """

    def override(**values: Any) -> None:
        for name, value in values.items():
            # `raising=True` is deliberate: a renamed setting should fail here rather than
            # silently create an attribute nothing reads.
            monkeypatch.setattr(dify_config, name, value)

    return override
