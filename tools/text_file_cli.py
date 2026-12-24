"""Manage UTF-8 text files in an operator-initialized training directory."""

from __future__ import annotations

import argparse
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile


_INDEX = ".text-file-training.sqlite3"
_RESERVED = re.compile(r"(?i:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)")


class TextFileError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _root_path(path: str | Path, *, create: bool = False) -> Path:
    root = Path(os.path.abspath(path))
    for directory in (*reversed(root.parents), root):
        try:
            info = directory.lstat()
        except FileNotFoundError as exc:
            if create and directory == root:
                directory.mkdir(mode=0o700)
                info = directory.lstat()
            else:
                raise TextFileError(3, "training root directory is missing") from exc
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise TextFileError(3, "training root must use ordinary directories")
    return root


def _identity(info: os.stat_result) -> str:
    return f"{info.st_dev}:{info.st_ino}"


def _file_info(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if _is_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise TextFileError(3, "only ordinary unlinked files are allowed")
    return info


def _connect(root: Path) -> sqlite3.Connection:
    index = root / _INDEX
    if _file_info(index) is None:
        raise TextFileError(3, "training root has not been initialized")
    _file_info(root / f"{_INDEX}-journal")
    _file_info(root / f"{_INDEX}-wal")
    _file_info(root / f"{_INDEX}-shm")
    connection = sqlite3.connect(index.as_uri() + "?mode=rw", uri=True, timeout=2)
    try:
        record = connection.execute("SELECT root_id FROM training_root").fetchone()
        if record != (_identity(root.lstat()),):
            raise TextFileError(3, "training root does not match its initialization")
    except (sqlite3.DatabaseError, TextFileError):
        connection.close()
        raise
    return connection


def initialize_root(path: str | Path) -> Path:
    """Initialize an empty directory from the trusted training harness."""
    root = _root_path(path, create=True)
    if _file_info(root / _INDEX) is not None:
        with closing(_connect(root)):
            return root
    if any(root.iterdir()):
        raise TextFileError(3, "training root must be empty before initialization")
    index = root / _INDEX
    with index.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(index)) as connection, connection:
            connection.execute("CREATE TABLE training_root (root_id TEXT NOT NULL)")
            connection.execute("INSERT INTO training_root VALUES (?)", (_identity(root.lstat()),))
            connection.execute(
                "CREATE TABLE owned_files (name TEXT PRIMARY KEY, file_id TEXT NOT NULL)"
            )
    except sqlite3.DatabaseError:
        index.unlink()
        raise
    return root


def _validate_name(name: str) -> None:
    if (
        len(name) <= 4
        or not name.lower().endswith(".txt")
        or any(char in '<>:"/\\|?*' or ord(char) < 32 for char in name)
        or not name[:-4].strip(". ")
        or _RESERVED.fullmatch(name.split(".", 1)[0].rstrip(" "))
    ):
        raise TextFileError(2, "expected a plain .txt filename without a path")


def _check_owned(path: Path, file_id: str) -> None:
    info = _file_info(path)
    if info is None:
        raise TextFileError(4, "file does not exist")
    if _identity(info) != file_id:
        raise TextFileError(3, "file was not created by this training tool")


def _read(path: Path, file_id: str) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or _identity(info) != file_id:
            raise TextFileError(3, "file changed during read")
        data = source.read()
    data.decode("utf-8")
    return data


def _update(path: Path, file_id: str, data: bytes) -> str:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as target:
        staged = Path(target.name)
        try:
            target.write(data)
            target.close()
            _check_owned(path, file_id)
            staged.replace(path)
            return _identity(path.lstat())
        finally:
            staged.unlink(missing_ok=True)


def _operate(root: Path, verb: str, name: str, content: str | None) -> bytes:
    _validate_name(name)
    path = root / name
    key = os.path.normcase(name)
    with closing(_connect(root)) as connection, connection:
        # Serialize the ownership check and filesystem operation across CLI processes.
        connection.execute("BEGIN IMMEDIATE")
        if verb == "create":
            if _file_info(path) is not None:
                raise TextFileError(5, "file already exists")
            data = content.encode("utf-8")
            try:
                target = path.open("xb")
            except FileExistsError as exc:
                raise TextFileError(5, "file already exists") from exc
            try:
                with target:
                    target.write(data)
                    file_id = _identity(os.fstat(target.fileno()))
                connection.execute(
                    "INSERT OR REPLACE INTO owned_files VALUES (?, ?)", (key, file_id)
                )
                connection.commit()
            except (OSError, sqlite3.DatabaseError):
                path.unlink(missing_ok=True)
                raise
            return b""

        info = _file_info(path)
        if info is None:
            raise TextFileError(4, "file does not exist")
        owned = connection.execute("SELECT file_id FROM owned_files WHERE name = ?", (key,)).fetchone()
        if owned != (_identity(info),):
            raise TextFileError(3, "file was not created by this training tool")
        file_id = owned[0]
        if verb == "read":
            return _read(path, file_id)
        if verb == "update":
            new_id = _update(path, file_id, content.encode("utf-8"))
            connection.execute("UPDATE owned_files SET file_id = ? WHERE name = ?", (new_id, key))
        else:
            _check_owned(path, file_id)
            path.unlink()
            connection.execute("DELETE FROM owned_files WHERE name = ?", (key,))
        return b""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", required=True, help="Initialized training root directory")
    commands = parser.add_subparsers(dest="verb", required=True)
    for verb, description in (
        ("create", "Create a new text file"),
        ("read", "Read the exact contents of a text file"),
        ("update", "Update the contents of an existing text file"),
        ("delete", "Delete an existing text file"),
    ):
        command = commands.add_parser(verb, help=description, description=description, allow_abbrev=False)
        command.add_argument("name", help="Plain .txt filename")
        if verb in {"create", "update"}:
            command.add_argument("content", help="UTF-8 text content")
    return parser


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stderr.reconfigure(encoding="utf-8", newline="\n", errors="backslashreplace")
    args = _parser().parse_args()
    try:
        result = _operate(_root_path(args.root), args.verb, args.name, getattr(args, "content", None))
        sys.stdout.buffer.write(result)
        return 0
    except TextFileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    except (OSError, sqlite3.DatabaseError, UnicodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 6


if __name__ == "__main__":
    raise SystemExit(main())
