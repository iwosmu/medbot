"""For every test: medbot's default data folder is a scratch one.

`medbot` with no --data-dir writes to ~/medbot-data/missions, the
operator's real mission log. A test that started medbot so (the kill -9
test of the watchdog did) left a "mission.started" there at every run of
the suite. Each test gives its own --data-dir; this is for the one that
forgets: MEDBOT_DATA_DIR is the default then, here and in every process a
test starts.
"""

import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def default_data_dir_is_a_scratch_folder(tmp_path_factory):
    os.environ["MEDBOT_DATA_DIR"] = str(tmp_path_factory.mktemp("default-data-dir"))
    os.environ["MEDBOT_NO_NETWORK_CHECK"] = "1"  # /api/links: no test connects to the internet (src/medbot/links.py)
    yield
    del os.environ["MEDBOT_DATA_DIR"], os.environ["MEDBOT_NO_NETWORK_CHECK"]
