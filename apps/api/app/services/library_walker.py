"""Directory-level library walk with mtime-based pruning.

Replaces the previous ``root.rglob("*")`` enumeration (which always listed
every directory and resolved every file) with an explicit ``os.scandir`` walk:

- Directories whose recorded ``st_mtime_ns`` matches (and are outside the
  start-of-scan grace window) are **pruned** in incremental mode: no readdir,
  no per-file stat.
- Every directory known from the fingerprint table is visited explicitly (one
  ``stat`` each), so pruning a parent never hides a change deeper in its tree;
  only directories without a fingerprint are discovered by ``readdir``.
- Thumbnail / quarantine roots and NAS-generated directories are excluded per
  *directory*, not per file.
- A directory is fingerprinted only when its mtime is identical before and
  after enumeration, so a directory modified mid-enumeration is re-walked next
  time instead of being trusted.

The walker knows nothing about photos: it yields ``(directory, DirEntry)`` for
supported files and exposes the sets the scanner needs for incremental cleanup.

Design: Design-document/incremental-scan-design.md (section 6).
"""

from __future__ import annotations

import logging
import os
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional

from .scan_state_service import (
    EXCLUDED_DIR_NAMES,
    MODE_INCREMENTAL,
    MODE_INCREMENTAL_VERIFY,
)
from .thumbnail import SUPPORTED_SUFFIXES

logger = logging.getLogger(__name__)


@dataclass
class DirectoryWalkStats:
    dirs_total: int = 0
    dirs_walked: int = 0
    dirs_pruned: int = 0
    excluded_dirs: int = 0
    # Fingerprinted directories that no longer exist.
    removed_dirs: int = 0
    # Directories whose mtime changed between pre- and post-enumeration stat.
    unstable_dirs: int = 0
    files_seen: int = 0


@dataclass
class LibraryWalkResult:
    stats: DirectoryWalkStats = field(default_factory=DirectoryWalkStats)
    # dir_path (configured spelling) -> st_mtime_ns, only for stable directories.
    new_fingerprints: dict[str, int] = field(default_factory=dict)
    walked_dirs: set[str] = field(default_factory=set)
    # Only populated in incremental mode (directories skipped entirely).
    pruned_dirs: set[str] = field(default_factory=set)
    # Only populated in verify mode: directories that *would* have been pruned.
    simulated_pruned_dirs: set[str] = field(default_factory=set)
    # "path: error" entries for unreadable directories/entries.
    errors: list[str] = field(default_factory=list)


class LibraryWalker:
    """Walk one library root, yielding supported files.

    ``mode`` is a :mod:`scan_state_service` ``MODE_*`` constant. Fingerprints
    are consulted in incremental mode and simulated in verify mode; full and
    rebuild modes walk everything.
    """

    def __init__(
        self,
        root: Path,
        *,
        mode: str,
        thumb_root: Path,
        quarantine_root: Path,
        fingerprints: Optional[dict[str, int]] = None,
        grace_seconds: int = 0,
        scan_started_at_ns: Optional[int] = None,
    ) -> None:
        self.root = root
        self.mode = mode
        self.thumb_root = thumb_root
        self.quarantine_root = quarantine_root
        self.fingerprints = fingerprints or {}
        started = scan_started_at_ns if scan_started_at_ns is not None else time.time_ns()
        self._grace_threshold_ns = started - int(max(0, grace_seconds)) * 1_000_000_000
        self.result = LibraryWalkResult()

    # ------------------------------------------------------------------
    def iter_files(self) -> Iterator[tuple[Path, os.DirEntry]]:
        """Yield ``(directory, entry)`` for every supported file under the root.

        Directories known from the fingerprint table are visited explicitly
        (one ``stat`` each) so that pruning a parent never hides changes in
        its subtree; directories without a fingerprint are discovered by
        ``readdir`` and walked together with their whole subtree.
        """
        stats = self.result.stats
        visited: set[str] = set()
        root_str = str(self.root)
        stack: list[Path] = [self.root]
        stack.extend(
            Path(path) for path in sorted(self.fingerprints) if path != root_str
        )
        while stack:
            directory = stack.pop()
            dir_str = str(directory)
            if dir_str in visited:
                continue
            visited.add(dir_str)
            if self._is_excluded(directory):
                stats.excluded_dirs += 1
                continue

            try:
                pre = directory.stat()
            except FileNotFoundError:
                # Removed since the last scan. Its parent's mtime changed, so
                # the parent is walked; the stale fingerprint is dropped at
                # commit time because the directory was not re-recorded.
                stats.removed_dirs += 1
                continue
            except OSError as exc:
                self._record_error(dir_str, exc)
                continue
            if not stat.S_ISDIR(pre.st_mode):
                # Path exists but is no longer a directory (replaced by a file).
                stats.removed_dirs += 1
                continue

            fingerprint = self.fingerprints.get(dir_str)
            unchanged = (
                fingerprint is not None
                and fingerprint == pre.st_mtime_ns
                and not self._in_grace_window(pre.st_mtime_ns)
            )
            if self.mode == MODE_INCREMENTAL and unchanged:
                stats.dirs_total += 1
                stats.dirs_pruned += 1
                self.result.pruned_dirs.add(dir_str)
                continue
            if self.mode == MODE_INCREMENTAL_VERIFY and unchanged:
                self.result.simulated_pruned_dirs.add(dir_str)

            try:
                with os.scandir(directory) as it:
                    entries = list(it)
            except FileNotFoundError:
                stats.removed_dirs += 1
                continue
            except OSError as exc:
                self._record_error(dir_str, exc)
                continue
            try:
                post = directory.stat()
            except OSError:
                post = pre

            stats.dirs_total += 1
            stats.dirs_walked += 1
            self.result.walked_dirs.add(dir_str)

            subdirectories: list[Path] = []
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        subdirectories.append(Path(entry.path))
                        continue
                    # Follow symlinks for files like the previous rglob+is_file()
                    # enumeration did; symlinked directories are not descended.
                    if not entry.is_file():
                        continue
                except OSError as exc:
                    self._record_error(entry.path, exc)
                    continue
                if Path(entry.name).suffix.lower() not in SUPPORTED_SUFFIXES:
                    continue
                stats.files_seen += 1
                yield directory, entry

            # Deterministic traversal: visit subdirectories in name order.
            stack.extend(sorted(subdirectories, key=lambda p: p.name, reverse=True))

            if pre.st_mtime_ns == post.st_mtime_ns and not self._in_grace_window(post.st_mtime_ns):
                self.result.new_fingerprints[dir_str] = post.st_mtime_ns
            else:
                stats.unstable_dirs += 1

    # ------------------------------------------------------------------
    def _in_grace_window(self, mtime_ns: int) -> bool:
        return mtime_ns >= self._grace_threshold_ns

    def _is_excluded(self, directory: Path) -> bool:
        if directory.name in EXCLUDED_DIR_NAMES:
            return True
        try:
            resolved = directory.resolve()
        except OSError:
            return False
        for excluded_root in (self.thumb_root, self.quarantine_root):
            try:
                resolved.relative_to(excluded_root)
                return True
            except ValueError:
                continue
        return False

    def _record_error(self, path: str, exc: OSError) -> None:
        self.result.errors.append(f"{path}: {exc}")
        logger.warning("scan_dir_error path=%s error=%s", path, exc)
