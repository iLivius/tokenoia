import os
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from tokenoia.identity import hash_account, machine_id


class IdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_machine_id_hashes_contents(self):
        (self.dir / "machine-id").write_text("0123abcd\n")
        self.assertEqual(machine_id(self.dir / "machine-id"), sha256(b"tokenoia:0123abcd").hexdigest()[:16])

    def test_machine_id_fallback_when_missing_or_empty(self):
        fb = self.dir / "state" / "machine-id"
        (self.dir / "empty").write_text("")
        first = machine_id(self.dir / "absent", fallback=fb)
        self.assertRegex(fb.read_text(), r"^[0-9a-f]{32}\n?$")
        self.assertEqual(first, sha256(b"tokenoia:" + fb.read_text().strip().encode()).hexdigest()[:16])
        self.assertEqual(machine_id(self.dir / "empty", fallback=fb), first)

    def test_the_fallback_is_private(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        fb = self.dir / "state" / "machine-id"
        machine_id(self.dir / "absent", fallback=fb)
        self.assertEqual(fb.stat().st_mode & 0o777, 0o600)

    def test_empty_fallback_is_replaced(self):
        # An empty fallback (an interrupted first write) must not hash to the one id every such machine would share.
        fb = self.dir / "machine-id"
        fb.write_text("")
        mid = machine_id(self.dir / "absent", fallback=fb)
        self.assertRegex(fb.read_text(), r"^[0-9a-f]{32}\n?$")
        self.assertEqual(mid, sha256(b"tokenoia:" + fb.read_text().strip().encode()).hexdigest()[:16])

    def test_hash_account_is_salted(self):
        self.assertEqual(hash_account("acct-123"), sha256(b"tokenoia-account:acct-123").hexdigest()[:16])
