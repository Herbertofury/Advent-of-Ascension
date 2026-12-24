"""Synthetic artifact receipt faults; no AoA build, source or runtime accessed."""
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
from pathlib import Path

from verify_local_artifact import open_regular, verify


class InventoryShapeTests(unittest.TestCase):
    def fixture(self, folder, members):
        jar = Path(folder) / 'generated.jar'
        with zipfile.ZipFile(jar, 'w') as archive:
            for name, body in members.items():
                archive.writestr(name, body)
        raw = jar.read_bytes()
        manifest = dict(artifact=dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()),
                        memberCount=len(members), members=[
                            dict(path=name, bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
                            for name, body in members.items()])
        return jar, manifest

    def test_empty_zip_cannot_satisfy_complete_candidate_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            jar, inventory = self.fixture(folder, {})
            with self.assertRaisesRegex(ValueError, 'member inventory'):
                verify(jar, inventory)

    def test_json_numeric_aliases_do_not_count_as_exact_integer_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            jar, inventory = self.fixture(folder, {'fixture.txt': b'x'})
            mutations = [
                lambda m: m.update(memberCount=True),
                lambda m: m.update(memberCount=1.0),
                lambda m: m['artifact'].update(bytes=float(m['artifact']['bytes'])),
                lambda m: m['members'][0].update(bytes=True),
                lambda m: m['members'][0].update(bytes=1.0),
                lambda m: m['members'][0].update(path=[]),
            ]
            for i, mutate in enumerate(mutations):
                with self.subTest(fault=i):
                    malformed = copy.deepcopy(inventory)
                    mutate(malformed)
                    with self.assertRaises(ValueError):
                        verify(jar, malformed)
            self.assertTrue(verify(jar, inventory)['passed'])

    def test_zero_byte_directory_and_member_remain_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            jar, inventory = self.fixture(folder, {'META-INF/': b'', 'marker': b''})
            result = verify(jar, inventory)
            self.assertEqual(result['completeMembersVerified'], 2)
            self.assertFalse(result['runtimeExecutionPerformed'])
            self.assertFalse(result['completeAoAPort'])
            invalid = copy.deepcopy(inventory)
            invalid['members'][0]['bytes'] = False
            with self.assertRaises(ValueError):
                verify(jar, invalid)

    def test_regular_file_links_remain_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            jar, inventory = self.fixture(folder, {'fixture.txt': b'x'})
            expected = Path(folder) / 'inventory.json'
            expected.write_text(json.dumps(inventory), encoding='utf-8')
            linked_jar = Path(folder) / 'linked.jar'
            linked_inventory = Path(folder) / 'linked.json'
            try:
                linked_jar.symlink_to(jar)
                linked_inventory.symlink_to(expected)
            except (OSError, NotImplementedError):
                self.skipTest('file symlinks are not available on this host')
            self.assertTrue(verify(linked_jar, inventory)['passed'])
            with open_regular(linked_inventory, 'r', encoding='utf-8') as stream:
                self.assertEqual(json.load(stream), inventory)

    def test_nonregular_descriptor_after_regular_preflight_is_closed(self):
        # Simulate replacement between stat and open with a real pipe
        # descriptor. No read from the pipe should be attempted.
        with tempfile.TemporaryDirectory() as folder:
            jar, _ = self.fixture(folder, {'fixture.txt': b'x'})
            read_fd, write_fd = os.pipe()
            try:
                with mock.patch('verify_local_artifact.os.open', return_value=read_fd) as opened:
                    with self.assertRaisesRegex(ValueError, 'Expected a regular file'):
                        open_regular(jar)
                    if hasattr(os, 'O_NONBLOCK'):
                        self.assertTrue(opened.call_args.args[1] & os.O_NONBLOCK)
                with self.assertRaises(OSError):
                    os.fstat(read_fd)
            finally:
                os.close(write_fd)
                try:
                    os.close(read_fd)
                except OSError:
                    pass

    def test_directory_rejected_before_read(self):
        with tempfile.TemporaryDirectory() as folder:
            _, inventory = self.fixture(folder, {'fixture.txt': b'x'})
            with self.assertRaisesRegex(ValueError, 'Expected a regular file'):
                verify(Path(folder), inventory)
            with self.assertRaisesRegex(ValueError, 'Expected a regular file'):
                open_regular(Path(folder), 'r', encoding='utf-8')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'named FIFO requires POSIX')
    def test_cli_artifact_and_inventory_fifo_fail_without_waiting_for_writer(self):
        with tempfile.TemporaryDirectory() as folder:
            jar, inventory = self.fixture(folder, {'fixture.txt': b'x'})
            expected = Path(folder) / 'inventory.json'
            expected.write_text(json.dumps(inventory), encoding='utf-8')
            fifo = Path(folder) / 'no-writer'
            os.mkfifo(fifo)
            script = Path(__file__).with_name('verify_local_artifact.py')
            pairs = [(fifo, expected), (jar, fifo)]
            linked = Path(folder) / 'fifo-link'
            linked.symlink_to(fifo)
            pairs.extend([(linked, expected), (jar, linked)])
            for artifact, manifest in pairs:
                with self.subTest(artifact=artifact.name, inventory=manifest.name):
                    result = subprocess.run([sys.executable, str(script), '--artifact', str(artifact),
                                             '--inventory', str(manifest)], capture_output=True,
                                            text=True, timeout=5)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('Expected a regular file', result.stderr)
                    self.assertNotIn('completeMembersVerified', result.stdout)


if __name__ == '__main__':
    unittest.main()
