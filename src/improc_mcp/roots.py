# SPDX-License-Identifier: Apache-2.0
"""Confinement of every path the server touches to the folders named when it was started."""
from __future__ import annotations

import os


class OutsideRoots(Exception):
    """A path is not inside any configured root, or is not an absolute path."""


def plain(path: str) -> str:
    r"""The path without the Windows prefix `\\?\` (or `\\?\UNC\`), which names the same file."""
    if os.name == "nt":
        path = path.replace("/", "\\") if path.startswith(("//?/", "\\\\?\\")) else path
        if path[:8].upper() == "\\\\?\\UNC\\":
            return "\\\\" + path[8:]
        if path.startswith("\\\\?\\"):
            return path[4:]
    return path


def as_given(path: str) -> str:
    """The path as it is written and shown: absolute and normalised, with links and drive letters kept."""
    return os.path.abspath(plain(path))


def _key(path: str) -> str:
    """The path as it is compared: links resolved, case folded where the file system ignores case."""
    return os.path.normcase(plain(os.path.realpath(as_given(path))))


class Roots:
    """The folders the server may read and write. Every path argument of every tool goes through `inside`."""

    def __init__(self, folders):
        self.folders = []
        keys = []
        for f in folders:
            if not f or not os.path.isabs(plain(f)):
                raise ValueError(f"root {f!r} is not an absolute path")
            folder = as_given(f)
            if not os.path.isdir(folder):
                raise ValueError(f"root {f!r} is not an existing folder")
            if _key(folder) not in keys:
                keys.append(_key(folder))
                self.folders.append(folder)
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
        """The path as given (absolute, normalised, links not resolved), or OutsideRoots. It need not exist.

        The check is made on the path with links, junctions and mapped drives resolved, so that a link that
        leads out of a root is refused; what is returned, written and shown keeps the form that was given."""
        if not isinstance(path, str) or not path.strip():
            raise OutsideRoots(f"{what}: no path given")
        if "\0" in path:
            raise OutsideRoots(f"{what}: not a path")
        if not os.path.isabs(plain(path)):
            raise OutsideRoots(f"{what} must be an absolute path, got {path!r}")
        given = as_given(path)
        if not self.contains(given):
            raise OutsideRoots(f"{what} {path!r} is outside the folders this server was started with "
                               f"({', '.join(self.folders)})")
        return given
