"""Read a local file that a person named (a command-line option, a config file): checked first.

The path is resolved (symlinks followed), must be a regular file with an
expected suffix, and no larger than a limit. So a typo or a wrong option
cannot make medbot read a device, a directory, a huge file or a file of
another kind. Raises FileNotFoundError when it is missing, ValueError when
it is the wrong kind of file. Nothing that comes from the network names a
file in medbot.

out_path() is the same for a file medbot writes at a person's word: the
suffix says what kind of file it is (so a slip cannot write over a shell
profile or a key file, which have none of those suffixes), and an existing
target must be a regular file.
"""

from __future__ import annotations

from pathlib import Path

MB = 1024 * 1024


def checked(path: str | Path, suffixes: tuple[str, ...], max_bytes: int, *, inside: str | Path | None = None) -> Path:
    """The resolved path, after the checks. `inside`: the file must also be in that directory."""
    resolved = Path(path).expanduser().resolve(strict=True)
    if inside is not None and not resolved.is_relative_to(Path(inside).resolve()):
        raise ValueError(f"{path}: must be inside {inside}")
    if not resolved.is_file():
        raise ValueError(f"{path}: not a regular file")
    if resolved.suffix.lower() not in suffixes:
        raise ValueError(f"{path}: expected a {' or '.join(suffixes)} file")
    size = resolved.stat().st_size
    if size > max_bytes:
        raise ValueError(f"{path}: {size} bytes, more than the {max_bytes} this reads")
    return resolved


def out_path(path: str | Path, suffixes: tuple[str, ...], *, inside: str | Path | None = None) -> Path:
    """The resolved path to write, after the checks. `inside`: the file must also be in that directory."""
    resolved = Path(path).expanduser().resolve()
    if inside is not None and not resolved.is_relative_to(Path(inside).expanduser().resolve()):
        raise ValueError(f"{path}: must be inside {inside}")
    if resolved.suffix.lower() not in suffixes:
        raise ValueError(f"{path}: expected a {' or '.join(suffixes)} file")
    if resolved.exists() and not resolved.is_file():
        raise ValueError(f"{path}: not a regular file")
    return resolved


def read_text(path: str | Path, suffixes: tuple[str, ...], max_bytes: int, **kw) -> str:
    return checked(path, suffixes, max_bytes, **kw).read_text(encoding="utf-8")


def read_bytes(path: str | Path, suffixes: tuple[str, ...], max_bytes: int, **kw) -> bytes:
    return checked(path, suffixes, max_bytes, **kw).read_bytes()
