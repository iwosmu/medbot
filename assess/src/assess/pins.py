"""Model weights are fetched by commit. A branch or a tag can move to other weights; a commit cannot."""

from __future__ import annotations


def is_commit(revision: str) -> bool:
    """A full 40-character Hugging Face commit id (hex)."""
    return len(revision) == 40 and all(c in "0123456789abcdef" for c in revision.lower())
