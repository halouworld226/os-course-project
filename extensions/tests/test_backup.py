"""Real-image integration tests; OS_TEST_SERVER selects an already built server."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "extensions/backup/backup.py"
SERVER = Path(os.environ.get("OS_TEST_SERVER", str(ROOT / "build/os_server.exe"))).resolve()


def digest(path):
    with open(path, "rb") as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
        return result.hexdigest()


class BackupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed_dir = tempfile.TemporaryDirectory(prefix="os-backup-seed-")
        cls.seed = Path(cls.seed_dir.name) / "disk.img"
        process = cls.start_server(Path(cls.seed_dir.name))
        cls.stop_server(process)
        cls.seed_hash = digest(cls.seed)

    @classmethod
    def tearDownClass(cls):
        cls.seed_dir.cleanup()

    @staticmethod
    def start_server(directory):
        process = subprocess.Popen([str(SERVER), "0", str(directory)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        output = queue.Queue()
        threading.Thread(target=lambda: output.put(process.stdout.readline()), daemon=True).start()
        try:
            line = output.get(timeout=15)
            if not line.startswith("PORT "):
                raise RuntimeError("server did not start: " + line)
        except Exception:
            BackupTests.stop_server(process)
            raise
        return process

    @staticmethod
    def stop_server(process):
        process.terminate()
        process.communicate(timeout=10)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="os-backup-test-")
        self.root = Path(self.temp.name)
        self.image = self.root / "disk.img"
        self.backup = self.root / "snapshot"
        shutil.copyfile(self.seed, self.image)

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, str(CLI), *map(str, args)],
                                capture_output=True, text=True, timeout=30)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        return result

    def make_backup(self):
        return self.cli("backup", "--image", self.image, "--output", self.backup)

    def backup_module(self):
        spec = importlib.util.spec_from_file_location("backup_tool", CLI)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_destination_claimed_during_copy_preserves_other_server_image(self):
        module = self.backup_module()
        original_copy = module.copy_verified
        competing_digest = []

        def interleaved_copy(source, destination):
            # Exercise a real server claiming the public destination before the
            # snapshot is ready. The callback controls scheduling, not file IO.
            process = self.start_server(self.backup)
            self.stop_server(process)
            competing_digest.append(digest(self.backup / "disk.img"))
            return original_copy(source, destination)

        with patch.object(module, "copy_verified", side_effect=interleaved_copy):
            with self.assertRaises((module.BackupError, OSError)):
                module.backup_image(self.image, self.backup)
        self.assertTrue((self.backup / "disk.img").exists(), "backup deleted another server's image")
        self.assertEqual(digest(self.backup / "disk.img"), competing_digest[0])
        self.assertFalse((self.backup / "manifest.json").exists())

    def test_unpublished_staging_image_cannot_be_mounted_during_copy(self):
        module = self.backup_module()
        original_copy = module.copy_verified

        def interleaved_copy(source, destination):
            self.assertFalse(self.backup.exists(), "incomplete backup is publicly visible")
            attempted = subprocess.run([str(SERVER), "--session", str(destination.parent)],
                                       input=b"", capture_output=True, timeout=10)
            self.assertNotEqual(attempted.returncode, 0, "staging image is not locked")
            self.assertIn(b"in use", attempted.stderr)
            return original_copy(source, destination)

        with patch.object(module, "copy_verified", side_effect=interleaved_copy):
            module.backup_image(self.image, self.backup)
        self.cli("verify", "--backup", self.backup)

    def test_empty_destination_claimed_during_copy_is_not_replaced(self):
        module = self.backup_module()
        original_copy = module.copy_verified

        def interleaved_copy(source, destination):
            self.backup.mkdir(exist_ok=True)
            return original_copy(source, destination)

        with patch.object(module, "copy_verified", side_effect=interleaved_copy):
            with self.assertRaises((module.BackupError, OSError)):
                module.backup_image(self.image, self.backup)
        self.assertEqual(list(self.backup.iterdir()), [])

    def test_publication_keeps_native_lock_until_final_image_is_installed(self):
        module = self.backup_module()
        original_publish = module.publish_directory

        def interleaved_publish(staging, output):
            self.assertFalse(output.exists())
            original_publish(staging, output)
            # The completed snapshot is now visible, but the publication guard
            # must still exclude a real server until backup_image releases it.
            attempted = subprocess.run([str(SERVER), "--session", str(output)],
                                       input=b"", capture_output=True, timeout=10)
            self.assertNotEqual(attempted.returncode, 0)
            self.assertIn(b"in use", attempted.stderr)

        with patch.object(module, "publish_directory", side_effect=interleaved_publish):
            module.backup_image(self.image, self.backup)
        self.assertEqual(list(self.root.glob(".snapshot.backup-*")), [])
        self.stop_server(self.start_server(self.backup))
        self.cli("verify", "--backup", self.backup)

    def test_failed_exclusive_copy_never_deletes_unowned_staging_file(self):
        module = self.backup_module()
        original_copy = module.copy_verified
        foreign = []

        def interleaved_copy(source, destination):
            destination.write_bytes(b"not created by backup")
            foreign.append(destination)
            return original_copy(source, destination)

        with patch.object(module, "copy_verified", side_effect=interleaved_copy):
            with self.assertRaises(FileExistsError):
                module.backup_image(self.image, self.backup)
        self.assertEqual(foreign[0].read_bytes(), b"not created by backup")
        self.assertFalse(self.backup.exists())

    def test_roundtrip_preserves_old_target_and_can_restore_new_target(self):
        self.make_backup()
        self.cli("verify", "--backup", self.backup)
        self.image.write_bytes(b"old target must survive")
        result = self.cli("restore", "--backup", self.backup, "--image", self.image)
        self.assertEqual(digest(self.image), self.seed_hash)
        self.assertEqual(Path(result["preserved_image"]).read_bytes(), b"old target must survive")
        fresh = self.root / "new.img"
        self.cli("restore", "--backup", self.backup, "--image", fresh)
        self.assertEqual(digest(fresh), self.seed_hash)
        # The restored image must also open in the real filesystem implementation.
        self.stop_server(self.start_server(self.root))

    def test_existing_backup_never_overwritten(self):
        self.make_backup()
        before = (self.backup / "manifest.json").read_bytes()
        self.cli("backup", "--image", self.image, "--output", self.backup, success=False)
        self.assertEqual((self.backup / "manifest.json").read_bytes(), before)

    def test_active_server_refuses_backup_and_restore(self):
        self.make_backup()
        process = self.start_server(self.root)
        try:
            for args in [("backup", "--image", self.image, "--output", self.root / "active"),
                         ("restore", "--backup", self.backup, "--image", self.image)]:
                result = self.cli(*args, success=False)
                self.assertIn("in use", result.stderr)
            self.assertEqual(digest(self.image), self.seed_hash)
        finally:
            self.stop_server(process)

    def test_corrupt_or_truncated_backup_leaves_target_untouched(self):
        self.make_backup()
        copied = self.backup / "disk.img"
        with copied.open("r+b") as stream:
            stream.seek(-1, 2)
            stream.write(b"x")
        for truncate in [False, True]:
            if truncate:
                with copied.open("r+b") as stream:
                    stream.truncate(8192)
            self.cli("verify", "--backup", self.backup, success=False)
            self.cli("restore", "--backup", self.backup, "--image", self.image, success=False)
            self.assertEqual(digest(self.image), self.seed_hash)
            self.assertEqual(list(self.root.glob("*.pre-restore*")), [])

    def test_invalid_format_rejected_even_when_sha_manifest_matches(self):
        self.make_backup()
        copied = self.backup / "disk.img"
        with copied.open("r+b") as stream:
            stream.write(b"BADMAGIC")
        manifest_path = self.backup / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["sha256"] = digest(copied)
        manifest_path.write_text(json.dumps(manifest))
        self.cli("restore", "--backup", self.backup, "--image", self.image, success=False)
        self.assertEqual(digest(self.image), self.seed_hash)

    def test_invalid_metadata_banks_refused_at_backup(self):
        with self.image.open("r+b") as stream:
            superblock = stream.read(4096)
            bank_size = int.from_bytes(superblock[28:32], "little")
            for offset in [4096, 4096 + bank_size]:
                stream.seek(offset)
                stream.write(bytes(bank_size))
        self.cli("backup", "--image", self.image, "--output", self.backup, success=False)
        self.assertFalse(self.backup.exists())

    def test_alias_targets_refused(self):
        self.make_backup()
        copied = self.backup / "disk.img"
        self.cli("restore", "--backup", self.backup, "--image", copied, success=False)
        hardlink = self.root / "alias.img"
        os.link(copied, hardlink)
        self.cli("restore", "--backup", self.backup, "--image", hardlink, success=False)
        self.assertEqual(digest(copied), self.seed_hash)

    def test_oversized_inode_with_valid_bank_checksum_is_refused(self):
        # InodeFs limits each file to 16 MiB. A matching checksum alone is insufficient.
        with self.image.open("r+b") as stream:
            superblock = stream.read(4096)
            bank_size = int.from_bytes(superblock[28:32], "little")
            blocks = int.from_bytes(superblock[24:28], "little")
            inode_offset = 16 + (blocks + 7) // 8
            for start in [4096, 4096 + bank_size]:
                stream.seek(start)
                data = bytearray(stream.read(bank_size))
                data[inode_offset + 16:inode_offset + 24] = (17 * 1024 * 1024).to_bytes(8, "little")
                data[8:12] = bytes(4)
                value = 2166136261
                for byte in data:
                    value = ((value ^ byte) * 16777619) % (1 << 32)
                data[8:12] = value.to_bytes(4, "little")
                stream.seek(start)
                stream.write(data)
        self.cli("backup", "--image", self.image, "--output", self.backup, success=False)
        self.assertFalse(self.backup.exists())

    def test_replace_io_error_preserves_target_and_cleans_staging(self):
        self.make_backup()
        self.image.write_bytes(b"original target")
        spec = importlib.util.spec_from_file_location("backup_tool", CLI)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # Inject only the otherwise hard-to-reproduce atomic rename failure.
        with patch.object(module.os, "replace", side_effect=OSError("injected rename failure")):
            with self.assertRaises(OSError):
                module.restore_image(self.backup, self.image)
        self.assertEqual(self.image.read_bytes(), b"original target")
        self.assertEqual(list(self.root.glob(".*.restore-*")), [])
        preserved = list(self.root.glob("disk.img.pre-restore-*"))
        self.assertEqual(len(preserved), 1)
        self.assertEqual(preserved[0].read_bytes(), b"original target")

    def test_symlink_paths_refused(self):
        link = self.root / "link.img"
        try:
            link.symlink_to(self.image)
        except OSError:
            self.skipTest("symlink creation unavailable to this Windows user")
        self.cli("backup", "--image", link, "--output", self.backup, success=False)
        self.assertFalse(self.backup.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
