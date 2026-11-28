"""Fails when a fixture holds personal data: emails, tokens, real UUIDs or home paths."""
import re
import unittest
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
# Hex-boundary lookarounds, not \b: \b misses a value glued to a word character such as "_".
UUID = re.compile(r"(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])", re.I)
# A raw Codex credit id is RateLimitResetCredit_ plus 32 lowercase hex digits; neither pattern above catches it.
CODEX_CREDIT_ID = re.compile(r"RateLimitResetCredit_|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])", re.I)
PLACEHOLDER_UUID = re.compile(r"0{8}-0{4}-0{4}-0{4}-\d{12}")   # 00000000-0000-0000-0000-000000000001; acc-1 style ids aren't UUIDs


class FixturesSanitizedTest(unittest.TestCase):
    def test_no_personal_data(self):
        files = sorted(p for p in FIXTURES.rglob("*") if p.is_file())
        if not files:
            self.skipTest("no fixtures yet")
        for p in files:
            text = p.read_text(errors="replace")
            with self.subTest(fixture=str(p.relative_to(FIXTURES))):
                # Failures list line numbers only: a failure must never print the value it caught.
                self.assertEqual(_lines_matching(EMAIL, text, allowed={"user@example.com"}), [])
                self.assertEqual(_lines_matching(re.compile(r"eyJ|\bsk-|/home/"), text), [])
                self.assertEqual(_lines_matching(UUID, text, allowed=PLACEHOLDER_UUID), [])
                self.assertEqual(_lines_matching(CODEX_CREDIT_ID, text), [])

    def test_codex_credit_id_patterns(self):
        raw = "0123456789abcdef0123456789abcdef"
        for text in (f"RateLimitResetCredit_{raw}", f'"id": "{raw}"', f"x_{raw}_y", "RateLimitResetCredit_cr-1"):
            self.assertTrue(CODEX_CREDIT_ID.search(text), text)
        for text in ('"id": "cr-1"', "acct-123", raw + "0", "0" + raw, raw[:31]):
            self.assertIsNone(CODEX_CREDIT_ID.search(text), text)

    def test_uuid_pattern_catches_glued_values(self):
        real = "123e4567-e89b-12d3-a456-426614174000"
        self.assertTrue(UUID.search(f"id_{real}_x"))
        self.assertIsNone(UUID.search("00000000-0000-0000-0000-000000000001" + "0"))
        self.assertTrue(PLACEHOLDER_UUID.fullmatch("00000000-0000-0000-0000-000000000001"))

    def test_guard_failure_does_not_echo_the_value(self):
        text = "ok\nmail bob@corp.example\nuser@example.com\nid_123e4567-e89b-12d3-a456-426614174000\n00000000-0000-0000-0000-000000000001"
        self.assertEqual(_lines_matching(EMAIL, text, allowed={"user@example.com"}), [2])
        self.assertEqual(_lines_matching(UUID, text, allowed=PLACEHOLDER_UUID), [4])
        self.assertEqual(_lines_matching(CODEX_CREDIT_ID, f"a\nRateLimitResetCredit_{'0' * 32}\nb"), [2])


def _lines_matching(pattern, text, allowed=()):
    """Return the numbers of the lines with a match that is neither in allowed nor a full match of it."""
    def flagged(match):
        if isinstance(allowed, re.Pattern):
            return not allowed.fullmatch(match.group())
        return match.group() not in allowed
    return [n for n, line in enumerate(text.splitlines(), 1) if any(flagged(m) for m in pattern.finditer(line))]
