"""For every test: medbot's default data folder is a scratch one.

`medbot` with no --data-dir writes to ~/medbot-data/missions, the
operator's real mission log. A test that started medbot so (the kill -9
test of the watchdog did) left a "mission.started" there at every run of
the suite. Each test gives its own --data-dir; this is for the one that
forgets: MEDBOT_DATA_DIR is the default then, here and in every process a
test starts. The medic fleet (PR #38) gets a scratch event spool and no
ClickHouse, and each sign-in test a fresh enrolled medic.
"""

from pathlib import Path

import pytest

from medic_gateway import MedicAccount, credentials

SLOW = {
    line.strip()
    for line in (Path(__file__).parent / "slow.txt").read_text().splitlines()
    if line.strip() and not line.startswith("#")
}


def pytest_collection_modifyitems(items):
    """Mark the tests of tests/slow.txt "slow", so that -m "not slow" is a fast run."""
    for item in items:
        if item.nodeid.split("[")[0] in SLOW:
            item.add_marker(pytest.mark.slow)


@pytest.fixture(scope="session", autouse=True)
def default_data_dir_is_a_scratch_folder(tmp_path_factory):
    # Child processes inherit these settings too, including watchdog and folder-lock tests.
    scratch = tmp_path_factory.mktemp("default-data-dir")
    with pytest.MonkeyPatch.context() as env:
        env.setenv("MEDBOT_DATA_DIR", str(scratch))
        env.setenv("MEDBOT_NO_NETWORK_CHECK", "1")  # /api/links: no test connects to the internet (src/medbot/links.py)
        env.setenv("MEDBOT_EVENTS_DB", str(tmp_path_factory.mktemp("fleet-events") / "fleet.sqlite"))
        env.setenv("MEDBOT_CLIPS_DIR", "")
        env.setenv("CLICKHOUSE_URL", "")
        yield


@pytest.fixture(scope="session")
def medic_credentials():
    return credentials()


@pytest.fixture
def enrolled_medic(medic_credentials):
    return MedicAccount(*medic_credentials)


@pytest.fixture(autouse=True)
def offline_public_calendar_pages(monkeypatch):
    """Unit and ASGI tests use local fixtures for publisher HTML."""
    async def offline(_client, _url):
        return ""

    monkeypatch.setattr("medbot.fleet_publisher._read_page", offline)
