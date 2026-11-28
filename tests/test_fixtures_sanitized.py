"""Fails when a fixture holds personal data: emails, tokens, real UUIDs or home paths."""
import re
import unittest
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
PLACEHOLDER_UUID = re.compile(r"0{8}-0{4}-0{4}-0{4}-\d{12}")   # 00000000-0000-0000-0000-000000000001; acc-1 style ids aren't UUIDs


class FixturesSanitizedTest(unittest.TestCase):
    def test_no_personal_data(self):
        files = sorted(p for p in FIXTURES.rglob("*") if p.is_file())
        if not files:
            self.skipTest("no fixtures yet")
        for p in files:
            text = p.read_text(errors="replace")
            with self.subTest(fixture=str(p.relative_to(FIXTURES))):
                self.assertEqual(set(EMAIL.findall(text)) - {"user@example.com"}, set())
                self.assertEqual(re.findall(r"eyJ|\bsk-|/home/", text), [])
                self.assertEqual([u for u in UUID.findall(text) if not PLACEHOLDER_UUID.fullmatch(u)], [])
