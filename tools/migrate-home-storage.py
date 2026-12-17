#!/usr/bin/env python3
"""Safely move a directory to another filesystem while retaining its path."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import sys


def _fingerprint(root):
    """Return deterministic content/link records for copy verification."""
    root = Path(root)
    records = []
    for path in sorted(root.rglob("*")):
        relative = str(path.relative_to(root))
        if path.is_symlink():
            records.append((relative, "link", os.readlink(path)))
        elif path.is_file():
            digest = sha256()
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            records.append((relative, "file", digest.hexdigest(), path.stat().st_mode & 0o7777))
        elif path.is_dir():
            records.append((relative, "directory", path.stat().st_mode & 0o7777))
    return records


def migrate(source, target):
    """Copy, verify, publish a symlink, and remove the old directory."""
    source, target = Path(source), Path(target)
    backup = source.with_name(source.name + ".migration-backup")
    if source.is_symlink():
        if source.resolve() == target.resolve() and target.is_dir():
            return
        raise ValueError(f"Refusing existing symlink: {source}")
    if not source.is_dir():
        raise ValueError(f"Missing source directory: {source}")
    if target.exists() or target.is_symlink() or backup.exists() or backup.is_symlink():
        raise ValueError(f"Destination or backup already exists: {target} or {backup}")

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(source, target, symlinks=True)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    if _fingerprint(source) != _fingerprint(target):
        shutil.rmtree(target)
        raise ValueError(f"Copy verification failed: {source}")
    source.rename(backup)
    try:
        source.symlink_to(target, target_is_directory=True)
    except BaseException:
        backup.rename(source)
        shutil.rmtree(target)
        raise
    shutil.rmtree(backup)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print(f"Usage: {Path(sys.argv[0]).name} SOURCE TARGET", file=sys.stderr)
        return 2
    migrate(args[0], args[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
