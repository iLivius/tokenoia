import unittest

from tokenoia.widgets import WidgetPresence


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

    def test_active_until_sender_vanishes(self):
        self.presence.set_active(":1.5", "1", True)
        self.assertTrue(self.presence.active)
        self.vanish(":1.5")
        self.assertFalse(self.presence.active)
        self.assertEqual(self.changes, [True, False])

    def test_sender_vanishing_drops_entries(self):
        for sender, instance in ((":1.5", "1"), (":1.5", "2"), (":1.6", "1")):
            self.presence.set_active(sender, instance, True)
        self.assertEqual(len(self.watched), 2)   # one watch per sender
        self.vanish(":1.5")
        self.assertTrue(self.presence.active)
        self.assertEqual(self.unwatched, [1])
        self.assertEqual(self.changes, [True])

    def test_explicit_false(self):
        self.presence.set_active(":1.5", "1", True)
        self.presence.set_active(":1.5", "1", False)
        self.assertFalse(self.presence.active)
        self.assertEqual(self.unwatched, [1])
        self.assertEqual(self.changes, [True, False])

    def test_repeats_change_nothing(self):
        self.presence.set_active(":1.5", "1", True)
        self.presence.set_active(":1.5", "1", True)
        self.presence.set_active(":1.6", "9", False)   # never active: no watch, no change
        self.assertEqual((len(self.watched), self.changes), (1, [True]))

    def test_one_of_two_instances_off_keeps_the_watch(self):
        self.presence.set_active(":1.5", "1", True)
        self.presence.set_active(":1.5", "2", True)
        self.presence.set_active(":1.5", "1", False)
        self.assertEqual((self.presence.active, self.unwatched), (True, []))
