# Offline image backup

Run from the repository root using Python 3.9 or newer. Stop the server before
backup or restore.

```powershell
python extensions/backup/backup.py backup --image extensions/data/disk.img --output extensions/snapshots/run-001
python extensions/backup/backup.py verify --backup extensions/snapshots/run-001
python extensions/backup/backup.py restore --backup extensions/snapshots/run-001 --image extensions/data/disk.img
```

The backup output must not already exist. Its parent directory, and the restore
target's parent, must exist. Commands print JSON on success and an error to
stderr with exit code 1 on failure; invalid CLI arguments return 2. The public
Python functions are `backup_image(image, output)`, `verify_backup(directory)`,
and `restore_image(directory, image)`; they return dictionaries and raise
`BackupError`, `OSError`, or `ValueError` on failure.

Backup creation copies into a private sibling directory, locks that staging
image throughout copying and verification, then publishes the complete directory
atomically without replacing any existing destination. A destination claimed
concurrently, including an empty directory, is preserved and causes failure.
Cleanup removes only files created by this invocation; unexpected files are
left in the staging directory for inspection. Linux publication requires
`renameat2(RENAME_NOREPLACE)` support and fails safely if unavailable.

Each backup contains a complete `disk.img` and `manifest.json` with its exact
size, SHA-256, OSINODE1 version, capacity and selected metadata generation.
Verification checks the superblock checksum and geometry and requires at least
one valid metadata bank, matching the filesystem's dual-bank mount behavior.
It also checks inode fields with the same limits as InodeFs. The older bank may
be invalid, as on a fresh image or an interrupted metadata write. This is not a
full filesystem checker: data payloads have no original on-image checksums.
SHA-256 detects changes relative to the captured snapshot; the manifest is not
an authenticated signature against intentional replacement of both files.

The tool acquires the same `<image>.lock` as InodeFs: Windows `CreateFileW`
with no sharing, Linux nonblocking exclusive `flock`. Locks remain held through
verification, copy and replacement. Verify/restore also lock the backup image
so that it cannot be mounted by a cooperating server during the operation.
Lock files are retained after release to preserve POSIX locking correctness.
For Windows backup publication, the staging guard is opened through a private
sibling anchor hard-linked to `disk.img.lock`. This allows directory rename
while the image stays locked. The anchor handle permits delete-sharing only,
still denying all competing image read/write locks; its extra link is removed
before releasing the guard. Published image locks continue using no sharing.
Symlinks, Windows junctions/reparse points and hard-linked image aliases are
rejected. Use trusted local directories; concurrent hostile directory renames
or writers that deliberately ignore the locking convention are outside scope.

Restore first copies and validates a staging file beside the destination.
An existing destination is copied, fsynced and hash-checked into a unique
`disk.img.pre-restore-<UTC timestamp>-<unique suffix>` before `os.replace`
atomically installs the staging image. Its path is returned as
`preserved_image`. A nonexistent target is supported and returns null for that
field. Validation/copy/rename errors leave the previous target intact. A
preserved image may remain after a failed replacement, allowing manual
inspection. This provides offline copy and process-level replacement safety,
not a claim of hardware or power-loss transactional durability.

All job recovery records remain inside the image; no sidecar runtime state is
needed to resume a backed-up unfinished job with the extension server.

```powershell
$env:OS_TEST_SERVER = (Resolve-Path build/os_server.exe).Path
python extensions/tests/test_backup.py
```

Tests start and stop their own real servers in temporary directories. They do
not terminate any existing demo server. Coverage includes round trip, native
active-server lock refusal, corrupt/truncated snapshots, invalid metadata,
target preservation, aliases and one injected atomic-rename I/O failure.
Controlled interleavings also verify that competing server images survive,
incomplete backups remain private, and the native lock spans publication.
Symlink coverage skips explicitly when Windows does not grant symlink creation.
Linux locking is implemented but requires separate Linux execution evidence.
