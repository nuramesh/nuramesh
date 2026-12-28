"""safe_join: the one way to put untrusted path parts under a base folder (#1891, ND474).

Stdlib only, pure apart from reading link targets with `Path.resolve`.

Limit (time of check to time of use): the proof holds only at the moment `safe_join` runs. Anyone
who can write inside the base can swap a component for a link before the caller opens the path.
For a folder a hostile party can write to, open with `O_NOFOLLOW` or `lstat` the final component
too (FileKeyRing does this for the file itself).
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath, PureWindowsPath

_DRIVE = re.compile(r"^[A-Za-z]:")


class UnsafePathError(ValueError):
    """A path part would leave the base folder or is not a plain relative name."""


def _check_part(part: object) -> str:
    if not isinstance(part, str) or not part:
        raise UnsafePathError("a path part must be a non-empty string")
    if "\x00" in part:
        raise UnsafePathError("a path part must not contain a NUL byte")
    if (
        part.startswith(("/", "\\"))
        or _DRIVE.match(part)
        or PurePosixPath(part).is_absolute()
        or PureWindowsPath(part).anchor
    ):
        raise UnsafePathError("a path part must be relative")
    names = re.split(r"[\\/]+", part)
    if ".." in names or "." in names:
        raise UnsafePathError("a path part must not contain '..' or '.'")
    return part


def safe_join(base: str | Path, *parts: str, resolve_last: bool = True) -> Path:
    """`base` joined with `parts`, proven to stay inside `base`.

    Refuses no parts, an empty part, a NUL byte, an absolute or drive part (POSIX or Windows
    form), any `..` or `.` component (both separators) and any result whose resolved path (every
    link followed) is not inside the resolved base. The returned path is the resolved base plus
    the given parts, so a link inside the base is not followed in the result and callers can
    still check the final component with `lstat`. With `resolve_last=False` the final component
    is not followed (only its parent must resolve inside), for callers that refuse a link on the
    file itself with their own `lstat` check. Raises `UnsafePathError`.
    """
    if not parts:
        raise UnsafePathError("safe_join needs at least one part")
    checked = [_check_part(p) for p in parts]
    try:
        root = Path(base).resolve()
        joined = root.joinpath(*checked)
        target = joined if resolve_last else joined.parent
        inside = target.resolve().is_relative_to(root)
    except (OSError, RuntimeError) as exc:  # a symlink loop raises RuntimeError on Python 3.12
        raise UnsafePathError("the path cannot be resolved (link loop or unreadable)") from exc
    if not inside:
        raise UnsafePathError("the path resolves outside the base folder")
    return joined
