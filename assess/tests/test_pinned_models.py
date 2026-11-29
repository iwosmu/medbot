"""Model weights are fetched by commit, never by a moving branch name."""

import pytest

from assess import find
from assess.providers import mlx
from assess.providers.base import ProviderError


def test_every_known_model_has_a_full_commit():
    for table in (mlx.REVISIONS, find.REVISIONS):
        for name, commit in table.items():
            assert len(commit) == 40 and int(commit, 16) >= 0, name
    assert mlx.DEFAULT_MODEL in mlx.REVISIONS and find.DEFAULT_MODEL in find.REVISIONS


def test_a_model_with_no_pin_needs_one():
    assert mlx.model_and_revision(mlx.DEFAULT_MODEL) == (mlx.DEFAULT_MODEL, mlx.REVISIONS[mlx.DEFAULT_MODEL])
    commit = "0123456789abcdef0123456789abcdef01234567"
    assert mlx.model_and_revision(f"someone/model@{commit}") == ("someone/model", commit)
    with pytest.raises(ProviderError, match="no pinned revision"):
        mlx.model_and_revision("someone/model")


def test_a_detector_with_no_pin_is_refused_before_any_download():
    with pytest.raises(ValueError, match="no pinned revision"):
        find.PersonDetector("someone/detector")


@pytest.mark.parametrize("revision", ["main", "v1.0", "abc123", "refs/pr/1", "g" * 40])
def test_a_branch_tag_or_short_id_is_not_a_pin(revision):
    # A branch or a tag can move to other weights after review; only a full commit cannot.
    with pytest.raises(ProviderError, match="40-character commit"):
        mlx.model_and_revision(f"someone/model@{revision}")
    with pytest.raises(ValueError, match="40-character commit"):
        find.PersonDetector(f"someone/detector@{revision}")
