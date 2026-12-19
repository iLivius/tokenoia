import unittest

from tokenoia.widgets import LEASE_SECONDS, WidgetPresence


class WidgetPresenceTest(unittest.TestCase):
    def setUp(self):
        self.watched = {}      # watch id -> (sender, on_vanished)
        self.unwatched = []
        self.changes = []
        self.next_id = 1
        self.presence = WidgetPresence(self.watch, self.unwatched.append, self.changes.append)

    def watch(self, sender, on_vanished):
        watch_id, self.next_id = self.next_id, self.next_id + 1
        self.watched[watch_id] = (sender, on_vanished)
        return watch_id

    def vanish(self, sender):
        for sender_, on_vanished in list(self.watched.values()):
            if sender_ == sender:
                on_vanished()

    def test_lease_is_five_minutes(self):
        self.assertEqual(LEASE_SECONDS, 300)

    def test_active_until_sender_vanishes(self):
        self.presence.set_active(":1.5", "1", True, 0.0)
        self.assertTrue(self.presence.active)
        self.vanish(":1.5")
        self.assertFalse(self.presence.active)
        self.assertEqual(self.changes, [True, False])

    def test_sender_vanishing_drops_entries(self):
        for sender, instance in ((":1.5", "1"), (":1.5", "2"), (":1.6", "1")):
            self.presence.set_active(sender, instance, True, 0.0)
        self.assertEqual(len(self.watched), 2)   # one watch per sender
        self.vanish(":1.5")
        self.assertTrue(self.presence.active)
        self.assertEqual(self.unwatched, [1])
        self.assertEqual(self.changes, [True])

    def test_explicit_false(self):
        self.presence.set_active(":1.5", "1", True, 0.0)
        self.presence.set_active(":1.5", "1", False, 1.0)
        self.assertFalse(self.presence.active)
        self.assertEqual(self.unwatched, [1])
        self.assertEqual(self.changes, [True, False])

    def test_repeats_change_nothing(self):
        self.presence.set_active(":1.5", "1", True, 0.0)
        self.presence.set_active(":1.5", "1", True, 60.0)
        self.presence.set_active(":1.6", "9", False, 60.0)   # never active: no watch, no change
        self.assertEqual((len(self.watched), self.changes), (1, [True]))

    def test_one_of_two_instances_off_keeps_the_watch(self):
        self.presence.set_active(":1.5", "1", True, 0.0)
        self.presence.set_active(":1.5", "2", True, 0.0)
        self.presence.set_active(":1.5", "1", False, 1.0)
        self.assertEqual((self.presence.active, self.unwatched), (True, []))

    def test_claim_lapses_after_the_lease(self):
        # A widget whose false never arrived: its claim goes once it is more than 5 minutes old.
        self.presence.set_active(":1.5", "1", True, 0.0)
        self.presence.expire(LEASE_SECONDS)
        self.assertTrue(self.presence.active)
        self.presence.expire(LEASE_SECONDS + 1)
        self.assertFalse(self.presence.active)
        self.assertEqual((self.changes, self.unwatched), ([True, False], [1]))

    def test_renewal_keeps_the_claim(self):
        self.presence.set_active(":1.5", "1", True, 0.0)
        self.presence.set_active(":1.5", "1", True, 240.0)   # the widget renews it every 60 s
        self.presence.expire(LEASE_SECONDS + 1)
        self.assertTrue(self.presence.active)
        self.presence.expire(240.0 + LEASE_SECONDS + 1)
        self.assertFalse(self.presence.active)
        self.assertEqual(self.changes, [True, False])

    def test_a_lapsed_instance_leaves_the_others(self):
        self.presence.set_active(":1.5", "1", True, 0.0)
        self.presence.set_active(":1.5", "2", True, 200.0)
        self.presence.expire(LEASE_SECONDS + 1)   # "1" lapses; "2" and the watch on :1.5 stay
        self.assertEqual((self.presence.active, self.unwatched, self.changes), (True, [], [True]))
        self.presence.set_active(":1.5", "1", False, LEASE_SECONDS + 2)   # "1" withdrawn late: nothing to drop
        self.assertEqual((self.presence.active, self.unwatched), (True, []))
        self.presence.expire(200.0 + LEASE_SECONDS + 1)
        self.assertEqual((self.presence.active, self.unwatched, self.changes), (False, [1], [True, False]))


if __name__ == "__main__":
    unittest.main()
