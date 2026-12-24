"""Synthetic artifact receipt faults; no AoA build, source or runtime accessed."""
import copy
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path

from verify_local_artifact import verify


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


if __name__ == '__main__':
    unittest.main()
