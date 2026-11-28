"""Use scratch mission storage and a fresh enrolled medic for each authentication test."""

import pytest

from medic_gateway import MedicAccount, credentials


@pytest.fixture(scope="session", autouse=True)
def default_data_dir_is_a_scratch_folder(tmp_path_factory):
    # Child processes inherit these settings too, including watchdog and folder-lock tests.
    scratch = tmp_path_factory.mktemp("default-data-dir")
    with pytest.MonkeyPatch.context() as env:
        env.setenv("MEDBOT_DATA_DIR", str(scratch / "missions"))
        env.setenv("MEDBOT_EVENTS_DB", str(scratch / "fleet.sqlite"))
        env.setenv("MEDBOT_CLIPS_DIR", "")
        env.setenv("CLICKHOUSE_URL", "")
        yield


@pytest.fixture(scope="session")
def medic_credentials():
    return credentials()


@pytest.fixture
def enrolled_medic(medic_credentials):
    return MedicAccount(*medic_credentials)
