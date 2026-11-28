import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from tokenoia.model import Credit, Offer, Provider
from tokenoia.notification import Urgency
from tokenoia.reminders import due_reminders

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
BERLIN = ZoneInfo("Europe/Berlin")
OFFER = Offer("a1b2c3d4", Provider.CLAUDE, "Free full reset", EXP, "https://clau.de/reset", False, T0, "m1")


def offer(exp, used=False):
    """Task 2's test offer, with that expiry and used flag."""
    return replace(OFFER, expires_at=exp, used=used)


class RemindersTest(unittest.TestCase):
    def test_72h_due_at_threshold(self):
        [r] = due_reminders([], [offer(EXP)], EXP - timedelta(hours=72), lambda k: False, BERLIN)
        self.assertEqual(r.notification.key, "offer:a1b2c3d4:72h")
        self.assertEqual(r.notification.title, "Claude offer expires in 3 d")
        self.assertEqual(r.notification.body,
                         "Free full reset expires Thu 10 Dec 23:00 (22:00 UTC). Redeem it at https://clau.de/reset.")
        self.assertEqual(r.notification.urgency, Urgency.NORMAL)
        self.assertEqual(r.notification.actions, (("snooze-1h", "Snooze 1 h"),))

    def test_long_sleep_sends_only_most_urgent(self):   # Review Focus 1
        [r] = due_reminders([], [offer(EXP)], EXP - timedelta(hours=10), lambda k: False, BERLIN)
        self.assertEqual(r.notification.key, "offer:a1b2c3d4:24h")
        self.assertEqual(set(r.keys_to_record), {"offer:a1b2c3d4:24h", "offer:a1b2c3d4:72h"})

    def test_1h_is_critical(self):
        [r] = due_reminders([], [offer(EXP)], EXP - timedelta(minutes=59), lambda k: False, BERLIN)
        self.assertEqual((r.notification.key, r.notification.urgency, r.notification.title),
                         ("offer:a1b2c3d4:1h", Urgency.CRITICAL, "Claude offer expires in 59 min"))
        self.assertEqual(r.notification.actions, ())   # no Snooze 1 h on the last reminder

    def test_nothing_after_expiry_or_when_used(self):
        self.assertEqual(due_reminders([], [offer(EXP)], EXP, lambda k: False), [])
        self.assertEqual(due_reminders([], [offer(EXP, used=True)], EXP - timedelta(hours=2), lambda k: False), [])

    def test_already_sent_suppressed(self):
        self.assertEqual(due_reminders([], [offer(EXP)], EXP - timedelta(hours=23), lambda k: k.endswith(":24h")), [])

    def test_credit_without_expiry_never_reminds(self):
        c = Credit("cr-9", None, None, EXP, None, "available", "codexRateLimits")
        self.assertEqual(due_reminders([c], [], EXP, lambda k: False), [])

    def test_credit_copy(self):
        exp = datetime(2026, 12, 2, 20, 30, 53, tzinfo=UTC)
        c = Credit("cr-1", "Referral reset", None, EXP - timedelta(days=30), exp, "available", "codexRateLimits")
        [r] = due_reminders([c], [], exp - timedelta(hours=24), lambda k: False, BERLIN)
        self.assertEqual(r.notification.title, "Codex reset credit expires in 1 d")
        self.assertEqual(r.notification.body,
                         "Referral reset expires Wed 02 Dec 21:30 (20:30 UTC). Redeem it in Codex before then.")

    def test_larger_offset_sent_does_not_hold_back_the_next(self):
        # The 72 h reminder went out earlier. Only the smallest passed offset's key counts, so the 24 h one is due.
        [r] = due_reminders([], [offer(EXP)], EXP - timedelta(hours=23), lambda k: k == "offer:a1b2c3d4:72h", BERLIN)
        self.assertEqual(r.notification.key, "offer:a1b2c3d4:24h")

    def test_offer_without_link(self):
        [r] = due_reminders([], [replace(offer(EXP), link=None)], EXP - timedelta(hours=72), lambda k: False, BERLIN)
        self.assertEqual(r.notification.body,
                         "Free full reset expires Thu 10 Dec 23:00 (22:00 UTC). Redeem it before then.")

    def test_untitled_credit(self):
        exp = datetime(2026, 12, 2, 20, 30, 53, tzinfo=UTC)
        c = Credit("cr-1", None, None, EXP - timedelta(days=30), exp, "available", "codexRateLimits")
        [r] = due_reminders([c], [], exp - timedelta(hours=24), lambda k: False, BERLIN)
        self.assertEqual(r.notification.body,
                         "A reset credit expires Wed 02 Dec 21:30 (20:30 UTC). Redeem it in Codex before then.")

    def test_one_reminder_per_item(self):
        # The credit has passed its 24 h offset, the offer its 1 h offset.
        c = Credit("cr-1", None, None, T0 - timedelta(days=1), T0 + timedelta(hours=2), "available", "codexRateLimits")
        reminders = due_reminders([c], [offer(T0 + timedelta(minutes=30))], T0, lambda k: False, BERLIN)
        self.assertEqual(sorted(r.notification.key for r in reminders), ["credit:cr-1:24h", "offer:a1b2c3d4:1h"])

    def test_snooze_button_on_24h_not_1h(self):
        # The credit has passed its 24 h offset, the offer its 1 h offset. A 1 h snooze of the 1 h reminder would end
        # at or after the expiry, so only the 24 h reminder gets the button.
        c = Credit("cr-1", None, None, T0 - timedelta(days=1), T0 + timedelta(hours=2), "available", "codexRateLimits")
        reminders = due_reminders([c], [offer(T0 + timedelta(minutes=30))], T0, lambda k: False, BERLIN)
        self.assertEqual({r.notification.key: r.notification.actions for r in reminders},
                         {"credit:cr-1:24h": (("snooze-1h", "Snooze 1 h"),), "offer:a1b2c3d4:1h": ()})
