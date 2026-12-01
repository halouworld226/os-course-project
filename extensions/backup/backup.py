"""Offline OSINODE1 image backup. Only Python's standard library is required."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import uuid


class BackupError(RuntimeError):
    pass


def safe_path(value):
    """Reject symlinks/junctions at every component, including dangling links."""
    path = Path(os.path.abspath(value))
    for component in [*reversed(path.parents), path]:
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise BackupError(f"symlink or reparse-point path is not supported: {component}")
    return path


def regular_image(path, allow_missing=False):
    safe_path(path)
    try:
        info = path.stat()
    except FileNotFoundError:
        if allow_missing:
            return
        raise BackupError(f"image does not exist: {path}")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise BackupError(f"image must be a regular file without hard-link aliases: {path}")


@contextmanager
def image_lock(image, allow_rename=False):
    """Match InodeFs: never unlink lock files (flock locks refer to inodes)."""
    lock = safe_path(str(image) + ".lock")
    if lock.exists():
        regular_image(lock)
    if os.name == "nt":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        # Private publication guards permit deletion of their sibling anchor,
        # while still denying READ/WRITE opens from InodeFs. Ordinary locks use 0.
        share = 4 if allow_rename else 0
        handle = kernel.CreateFileW(str(lock), 0xC0000000, share, None, 4, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            raise BackupError(f"disk image is already in use or inaccessible: {image}")
        try:
            yield
        finally:
            kernel.CloseHandle(handle)
    else:
        import fcntl
        descriptor = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise BackupError(f"disk image is already in use or inaccessible: {image}") from exc
            yield
        finally:
            os.close(descriptor)


@contextmanager
def staging_image_lock(staging):
    """Keep the image locked through publication, including on Windows.

    Windows refuses to rename a directory with a handle opened inside it. Open
    a private sibling anchor instead, then hard-link that same locked file into
    the staging directory. The server sees the same locked file object through
    disk.img.lock. Delete the sibling anchor before releasing its handle.
    """
    lock = staging / "disk.img.lock"
    if os.name == "nt":
        anchor = Path(str(staging) + ".lock")
        with anchor.open("xb"):
            pass
        with image_lock(staging, allow_rename=True):
            try:
                os.link(anchor, lock)
                yield
            finally:
                anchor.unlink()
    else:
        with lock.open("xb"):
            pass
        with image_lock(staging / "disk.img"):
            yield


def checksum(data, offset):
    data = bytearray(data)
    saved = int.from_bytes(data[offset:offset + 4], "little")
    data[offset:offset + 4] = bytes(4)
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value == saved


def inspect_image(image):
    """Validate version/geometry and mountable metadata, matching InodeFs v1.

    This is not fsck: data payloads have no on-image checksum. SHA-256 protects
    the complete snapshot after capture, including its recovery records.
    """
    regular_image(image)
    capacity = image.stat().st_size
    with image.open("rb") as stream:
        superblock = stream.read(4096)
        def field(data, offset, width=4):
            return int.from_bytes(data[offset:offset + width], "little")
        if (len(superblock) != 4096 or superblock[:8] != b"OSINODE1"
                or field(superblock, 8) != 1 or field(superblock, 12) != 4096
                or field(superblock, 32) != 8192 or not checksum(superblock, 40)):
            raise BackupError("invalid or unsupported disk superblock")
        blocks, bank_size, data_offset = [field(superblock, offset) for offset in (24, 28, 36)]
        bitmap_size = (blocks + 7) // 8
        if (capacity != field(superblock, 16, 8) or not blocks
                or bank_size < 16 + bitmap_size + 8192 * 96 or bank_size > 2 * 1024 * 1024
                or data_offset != 4096 + 2 * bank_size or data_offset + blocks * 4096 > capacity):
            raise BackupError("invalid disk image geometry")
        generations = []
        for bank in range(2):
            stream.seek(4096 + bank * bank_size)
            data = stream.read(bank_size)
            generation = field(data, 0, 8)
            if len(data) != bank_size or not generation or not checksum(data, 8):
                continue
            inode_start = 16 + bitmap_size
            valid = field(data, inode_start) == 2
            for index in range(8192):
                offset = inode_start + index * 96
                kind, parent, first = [field(data, offset + delta) for delta in (0, 4, 8)]
                if (kind > 2 or parent >= 8192 or (first != 0xFFFFFFFF and first >= blocks)
                        or field(data, offset + 16, 8) > 16 * 1024 * 1024
                        or b"\0" not in data[offset + 24:offset + 88]):
                    valid = False
                    break
            if valid:
                generations.append(generation)
        if not generations:
            raise BackupError("both inode metadata banks are invalid")
    return {"format": "OSINODE1", "format_version": 1, "capacity": capacity,
            "metadata_generation": max(generations)}


def sha256(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def copy_verified(source, destination):
    """Exclusive create and full readback; caller owns cleanup and image locks."""
    created = False
    try:
        with source.open("rb") as incoming, destination.open("xb") as outgoing:
            created = True
            shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        if source.stat().st_size != destination.stat().st_size or sha256(source) != sha256(destination):
            raise BackupError("copied image failed size/hash verification")
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise


def publish_directory(staging, output):
    """Atomically publish without replacing any existing destination path."""
    safe_path(output)
    if os.path.lexists(output):
        raise BackupError("backup output was created by another process")
    if os.name == "nt":
        # Windows rename never replaces an existing destination, even if empty.
        os.rename(staging, output)
    elif sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, "renameat2", None)
        if rename is None:
            raise BackupError("atomic backup publication requires Linux renameat2")
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        # AT_FDCWD and RENAME_NOREPLACE: close the check/rename race as well.
        if rename(-100, os.fsencode(staging), -100, os.fsencode(output), 1) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(output))
    else:
        raise BackupError("atomic backup publication is supported on Windows and Linux")


def backup_paths(directory):
    directory = safe_path(directory)
    if not directory.is_dir():
        raise BackupError(f"backup directory does not exist: {directory}")
    image, manifest = safe_path(directory / "disk.img"), safe_path(directory / "manifest.json")
    regular_image(image)
    regular_image(manifest)
    return directory, image, manifest


def verify_unlocked(directory):
    directory, image, manifest_path = backup_paths(directory)
    if manifest_path.stat().st_size > 65536:
        raise BackupError("invalid backup manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict) or manifest.get("backup_version") != 1
            or manifest.get("image") != "disk.img" or manifest.get("size") != image.stat().st_size
            or manifest.get("sha256") != sha256(image)):
        raise BackupError("backup manifest, image size or SHA-256 mismatch")
    if manifest.get("filesystem") != inspect_image(image):
        raise BackupError("backup filesystem metadata mismatch")
    return manifest


def backup_image(image, output):
    image, output = safe_path(image), safe_path(output)
    regular_image(image)
    if output.exists() or not output.parent.is_dir():
        raise BackupError("backup output must not exist and its parent must exist")
    with image_lock(image):
        filesystem = inspect_image(image)
        # A private sibling remains invisible at the public path until complete.
        staging = Path(tempfile.mkdtemp(prefix="." + output.name + ".backup-", dir=output.parent))
        owned = []
        locked = False
        published = False
        try:
            copied = staging / "disk.img"
            lock_path = staging / "disk.img.lock"
            with staging_image_lock(staging):
                owned.append(lock_path)
                locked = True
                copy_verified(image, copied)
                owned.append(copied)
                if inspect_image(copied) != filesystem:
                    raise BackupError("copied filesystem metadata mismatch")
                manifest = {"backup_version": 1, "image": "disk.img", "size": copied.stat().st_size,
                            "sha256": sha256(copied), "filesystem": filesystem,
                            "created_utc": datetime.now(timezone.utc).isoformat()}
                manifest_path = staging / "manifest.json"
                with manifest_path.open("x", encoding="utf-8") as stream:
                    owned.append(manifest_path)
                    json.dump(manifest, stream, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                verify_unlocked(staging)
                publish_directory(staging, output)
                published = True
        finally:
            if not published:
                # Never traverse/remove the public output or unexpected content.
                # If another process won our private lock, preserve that directory.
                if locked:
                    for path in reversed(owned):
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            pass
                try:
                    staging.rmdir()
                except OSError:
                    pass
    return {"backup": str(output), **manifest}


def verify_backup(directory):
    directory, image, _ = backup_paths(directory)
    with image_lock(image):
        return {"backup": str(directory), "verified": True, **verify_unlocked(directory)}


def restore_image(directory, image):
    directory, source, _ = backup_paths(directory)
    image = safe_path(image)
    regular_image(image, allow_missing=True)
    if image.is_relative_to(directory) or not image.parent.is_dir():
        raise BackupError("restore destination must be outside the backup and have an existing parent")
    preserved = None
    staging = None
    # Both locks remain held through validation, copying and atomic replacement.
    with image_lock(source), image_lock(image):
        manifest = verify_unlocked(directory)
        regular_image(image, allow_missing=True)
        try:
            staging = image.parent / ("." + image.name + ".restore-" + uuid.uuid4().hex)
            copy_verified(source, staging)
            if sha256(staging) != manifest["sha256"] or inspect_image(staging) != manifest["filesystem"]:
                raise BackupError("restore staging verification failed")
            if image.exists():
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
                preserved = image.with_name(image.name + ".pre-restore-" + stamp + "-" + uuid.uuid4().hex)
                try:
                    copy_verified(image, preserved)
                except BaseException:
                    preserved.unlink(missing_ok=True)
                    raise
            os.replace(staging, image)
        finally:
            if staging is not None:
                staging.unlink(missing_ok=True)
    return {"image": str(image), "sha256": manifest["sha256"],
            "preserved_image": str(preserved) if preserved else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup")
    backup.add_argument("--image", required=True)
    backup.add_argument("--output", required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--backup", required=True)
    restore = commands.add_parser("restore")
    restore.add_argument("--backup", required=True)
    restore.add_argument("--image", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            result = backup_image(args.image, args.output)
        elif args.command == "verify":
            result = verify_backup(args.backup)
        else:
            result = restore_image(args.backup, args.image)
        print(json.dumps(result, indent=2))
        return 0
    except (BackupError, OSError, ValueError) as error:
        print(f"backup: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
