import unittest
from dataclasses import replace

from tokenoia.notification import Notification, Urgency
from tokenoia.notifier import RecordingNotifier, notify_args


class NotifyArgsTest(unittest.TestCase):
    def test_body_flattened_and_escaped(self):
        self.assertEqual(notify_args(Notification("k", "T", "line one\nline <two> & more")).body,
                         "line one line &lt;two&gt; &amp; more")

    def test_actions_and_hints(self):
        a = notify_args(Notification("k", "T", "B", Urgency.CRITICAL, (("snooze-1h", "Snooze 1 h"),)))
        self.assertEqual(a.actions, ["default", "Open Tokenoia", "snooze-1h", "Snooze 1 h"])
        self.assertEqual(a.hints, {"desktop-entry": ("s", "io.github.tokenoia"), "urgency": ("y", 2)})
        self.assertEqual((a.app_name, a.replaces_id, a.expire_timeout), ("Tokenoia", 0, -1))

    def test_without_the_desktop_entry(self):
        # For a process about to leave the bus: GNOME drops a known app's notifications when their sender leaves.
        n = Notification("k", "T", "B", Urgency.CRITICAL, (("snooze-1h", "Snooze 1 h"),))
        a = notify_args(n, desktop_entry=False)
        self.assertEqual(a.hints, {"urgency": ("y", 2)})
        self.assertEqual(replace(a, hints=notify_args(n).hints), notify_args(n))   # only that hint differs

    def test_more_than_two_buttons_rejected(self):
        with self.assertRaises(ValueError):
            notify_args(Notification("k", "T", "B", actions=(("a", "A"), ("b", "B"), ("c", "C"))))

    def test_two_buttons_allowed(self):
        a = notify_args(Notification("k", "T", "B", actions=(("a", "A"), ("b", "B"))))
        self.assertEqual(a.actions, ["default", "Open Tokenoia", "a", "A", "b", "B"])

    def test_carriage_returns_and_runs_of_spaces(self):
        self.assertEqual(notify_args(Notification("k", "T", "one\r\ntwo   three\rfour")).body, "one two three four")

    def test_title_and_icon(self):
        # The spec makes the summary plain text, so the title goes out unchanged.
        a = notify_args(Notification("k", "Tom & Jerry <3", "B"))
        self.assertEqual((a.summary, a.app_icon), ("Tom & Jerry <3", "io.github.tokenoia"))


class RecordingNotifierTest(unittest.TestCase):
    def test_records_and_returns_increasing_ids(self):
        notifier, n1, n2 = RecordingNotifier(), Notification("k1", "T", "B"), Notification("k2", "T", "B")
        first, second = notifier.send(n1), notifier.send(n2)
        self.assertTrue(0 < first < second)
        self.assertEqual(notifier.sent, [n1, n2])
