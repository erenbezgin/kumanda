"""Shared test setup.

pytest's ``tmp_path`` folders live under %TEMP%, which the bridge refuses as
a session folder (agy writes there without asking). Tests use those folders
as stand-ins for real projects, so the temp check only knows a fake temp
folder here; tests of the rule itself call ``config.is_temp_path`` directly.
"""

import pytest

from kumanda_bridge import config


@pytest.fixture(autouse=True)
def fake_temp_dir(tmp_path_factory, monkeypatch):
    fake = tmp_path_factory.mktemp("fake-system-temp")
    monkeypatch.setattr(config, "temp_check", lambda path: config.is_path_allowed(path, [str(fake)]))
    return fake
