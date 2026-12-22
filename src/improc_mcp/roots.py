# SPDX-License-Identifier: Apache-2.0
"""Confinement of every path the server touches to the folders named when it was started."""
from __future__ import annotations

import os


class OutsideRoots(Exception):
    """A path is not inside any configured root, or is not an absolute path."""


def _key(path: str) -> str:
    """The path as it is compared: links resolved, case folded where the file system ignores case."""
    return os.path.normcase(os.path.realpath(path))


class Roots:
    """The folders the server may read and write. Every path argument of every tool goes through `inside`."""

    def __init__(self, folders):
        self.folders = []
        for f in folders:
            if not f or not os.path.isabs(f):
                raise ValueError(f"root {f!r} is not an absolute path")
            real = os.path.realpath(f)
            if not os.path.isdir(real):
                raise ValueError(f"root {f!r} is not an existing folder")
            if real not in self.folders:
                self.folders.append(real)
        if not self.folders:
            raise ValueError("no root given")

    def contains(self, path: str) -> bool:
        key = _key(path)
        for root in self.folders:
            rkey = _key(root)
            try:
                if os.path.commonpath([key, rkey]) == rkey:
                    return True
            except ValueError:                       # different drives
                continue
        return False

    def inside(self, path, what: str = "path") -> str:
        """The path with links resolved, or OutsideRoots. The path need not exist."""
        if not isinstance(path, str) or not path.strip():
            raise OutsideRoots(f"{what}: no path given")
        if "\0" in path:
            raise OutsideRoots(f"{what}: not a path")
        if not os.path.isabs(path):
            raise OutsideRoots(f"{what} must be an absolute path, got {path!r}")
        real = os.path.realpath(path)
        if not self.contains(real):
            raise OutsideRoots(f"{what} {path!r} is outside the folders this server was started with "
                               f"({', '.join(self.folders)})")
        return real
