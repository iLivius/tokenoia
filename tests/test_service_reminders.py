import asyncio
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from time import tzset
from unittest import mock
from zoneinfo import ZoneInfo

from tokenoia import service as service_module
from tokenoia.cli import main
from tokenoia.config import Config, QuietHours
from tokenoia.model import Offer, Provider
from tokenoia.notification import Urgency
from tokenoia.notifier import RecordingNotifier
from tokenoia.service import Service
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
BERLIN = ZoneInfo("Europe/Berlin")
OFFER = Offer("a1b2c3d4", Provider.CLAUDE, "Free full reset", EXP, "https://clau.de/reset", False, T0, "m1")


def offer(exp, used=False):
    """Task 2's test offer, with that expiry and used flag."""
    return replace(OFFER, expires_at=exp, used=used)


class FlakyNotifier(RecordingNotifier):
    """A RecordingNotifier whose first send() fails: it returns None and records nothing."""

    def __init__(self):
        super().__init__()
        self.failed_once = False

    def send(self, n):
        if not self.failed_once:
            self.failed_once = True
            return None
        return super().send(n)


class ServiceRemindersTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "t.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.store.add_offer(offer(EXP))
        self.notifier = RecordingNotifier()
        self.clock = FakeClock(EXP - timedelta(hours=72))   # 23:00 in Berlin
        self.make()

    def make(self, **config):
        self.svc = Service(Config(**config), self.store, self.notifier, self.clock, BERLIN)

    def use_zone(self, zone):
        """Sets TZ, the system zone, until the test ends. Like a zone change, it reaches only code that calls tzset."""
        old = os.environ.get("TZ")

        def restore():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            tzset()

        self.addCleanup(restore)
        os.environ["TZ"] = zone

    def test_tick_sends_due_reminder_once(self):
        self.assertEqual([n.title for n in self.svc.tick()], ["Claude offer expires in 3 d"])
        self.assertEqual(self.svc.tick(), [])

    def test_snooze_resends_after_an_hour(self):
        [n] = self.svc.tick()
        self.svc.on_action(n.key, "snooze-1h", None)
        self.clock.advance(timedelta(minutes=59))
        self.assertEqual(self.svc.tick(), [])
        self.clock.advance(timedelta(minutes=2))
        self.assertEqual([x.title for x in self.svc.tick()], ["Claude offer expires in 2 d 22 h"])
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual(self.svc.tick(), [])   # the snooze was cleared

    def test_snooze_superseded_by_smaller_offset(self):
        self.clock.advance(timedelta(hours=48))
        [n] = self.svc.tick()
        self.assertEqual(n.key, "offer:a1b2c3d4:24h")   # EXP - 24 h
        self.svc.on_action(n.key, "snooze-1h", None)
        # EXP - 50 min: the snooze is due, and the 1 h offset has passed.
        self.clock.advance(timedelta(hours=23, minutes=10))
        self.assertEqual([(x.key, x.urgency) for x in self.svc.tick()],
                         [("offer:a1b2c3d4:1h", Urgency.CRITICAL)])   # one reminder, not two
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [])   # the snooze was cleared

    def test_failed_send_retried_next_tick(self):   # Review Focus 4
        self.notifier = FlakyNotifier()
        self.make()
        self.assertEqual(self.svc.tick(), [])
        self.assertFalse(self.store.is_sent("offer:a1b2c3d4:72h"))
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual([n.key for n in self.svc.tick()], ["offer:a1b2c3d4:72h"])
        self.assertEqual(self.svc.tick(), [])
        self.assertEqual(len(self.notifier.sent), 1)

    def test_quiet_hours_hold_until_end(self):
        self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30)))
        sent = []
        for minute in range(512):   # every minute from 23:00 to 07:31 Berlin
            sent += [(minute, n.title) for n in self.svc.tick()]
            self.clock.advance(timedelta(minutes=1))
        # One notification, from the 07:30 tick, with the countdown at 07:30.
        self.assertEqual(sent, [(510, "Claude offer expires in 2 d 15 h")])

    def test_quiet_hours_send_critical_at_once(self):
        self.store.add_offer(replace(offer(EXP - timedelta(hours=71, minutes=1)), id="b2"))   # expires 23:59 Berlin
        self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30)))
        self.assertEqual([(n.title, n.urgency) for n in self.svc.tick()],
                         [("Claude offer expires in 59 min", Urgency.CRITICAL)])

    def test_quiet_hours_follow_a_system_zone_change(self):
        self.use_zone("Europe/Berlin")
        svc = Service(Config(quiet_hours=QuietHours(time(22, 30), time(7, 30))), self.store, self.notifier, self.clock)
        self.assertEqual(svc.tick(), [])   # 23:00 in Berlin: held
        self.use_zone("Europe/London")
        self.assertEqual([n.key for n in svc.tick()], ["offer:a1b2c3d4:72h"])   # 22:00 in London: before quiet hours

    def test_mute_records_without_sending(self):
        self.make(mute_notifications=True)
        self.assertEqual((self.svc.tick(), self.notifier.sent), ([], []))
        self.assertTrue(self.store.is_sent("offer:a1b2c3d4:72h"))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT shared FROM notify_log WHERE key = 'offer:a1b2c3d4:72h'").fetchone(),
                             (0,))

    def test_snooze_due_in_quiet_hours_waits_for_their_end(self):
        self.make(quiet_hours=QuietHours(time(23, 30), time(7, 30)))   # they start 30 min after the clock
        [n] = self.svc.tick()
        self.svc.on_action(n.key, "snooze-1h", None)
        self.clock.advance(timedelta(minutes=61))   # 00:01: the snooze is due, during quiet hours
        self.assertEqual(self.svc.tick(), [])
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [n.key])   # held, so the snooze stays
        self.clock.advance(timedelta(hours=7, minutes=29))   # 07:30
        self.assertEqual([x.title for x in self.svc.tick()], ["Claude offer expires in 2 d 15 h"])
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [])
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual(self.svc.tick(), [])

    def test_mute_clears_due_snooze(self):
        [n] = self.svc.tick()
        self.svc.on_action(n.key, "snooze-1h", None)
        self.make(mute_notifications=True)
        self.clock.advance(timedelta(minutes=61))
        self.assertEqual(self.svc.tick(), [])
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [])
        self.assertEqual(self.notifier.sent, [n])

    def test_default_action_does_nothing(self):
        [n] = self.svc.tick()
        self.svc.on_action(n.key, "default", "token")
        self.clock.advance(timedelta(minutes=61))
        self.assertEqual(self.svc.tick(), [])
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [])

    def test_default_action_opens_the_dashboard(self):
        opened = []
        svc = Service(Config(), self.store, self.notifier, self.clock, BERLIN, open_dashboard=opened.append)
        [n] = svc.tick()
        svc.on_action(n.key, "default", "tok")
        svc.on_action(n.key, "default", None)   # the server sent no token
        self.assertEqual(opened, ["tok", None])
        self.assertEqual(self.store.due_snoozes(self.clock.now() + timedelta(hours=2)), [])   # and snoozed nothing

    def test_a_failing_dashboard_is_logged_by_type(self):
        def fail(token):
            raise RuntimeError(f"the dashboard failed with {token}")

        svc = Service(Config(), self.store, self.notifier, self.clock, BERLIN, open_dashboard=fail)
        with self.assertLogs("tokenoia.service", "WARNING") as logs:
            svc.on_action("offer:a1b2c3d4:72h", "default", "secret-token")   # not raised
        self.assertEqual(logs.output, ["WARNING:tokenoia.service:Opening the dashboard failed (RuntimeError)"])

    def test_snooze_doesnt_open_the_dashboard(self):
        opened = []
        svc = Service(Config(), self.store, self.notifier, self.clock, BERLIN, open_dashboard=opened.append)
        [n] = svc.tick()
        svc.on_action(n.key, "snooze-1h", "tok")
        self.assertEqual(opened, [])
        self.assertEqual(self.store.due_snoozes(self.clock.now() + timedelta(minutes=61)), [n.key])


class ServiceCommandTest(unittest.TestCase):
    def test_service_command_runs_the_service_with_its_env(self):
        env = {"HOME": "/nonexistent"}
        with mock.patch.object(service_module, "run_service", return_value=2) as run_service:
            self.assertEqual(main(["service"], env=env), 2)
        run_service.assert_called_once_with(env)


class TickLoopTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_tick_logged_and_ticking_goes_on(self):
        ticks = []

        class FailingOnce:
            def tick(self):
                ticks.append(len(ticks))
                if len(ticks) == 1:
                    raise RuntimeError("the tick failed")

        with mock.patch.object(service_module, "TICK_SECONDS", 0.01), \
                self.assertLogs("tokenoia.service", "ERROR") as logs:
            ticking = asyncio.create_task(service_module._tick_forever(FailingOnce()))
            while len(ticks) < 3:   # the first tick ran at once; the loop went on after it failed
                await asyncio.sleep(0.01)
            ticking.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await ticking
        [record] = logs.records
        self.assertIs(record.exc_info[0], RuntimeError)
        self.assertEqual(record.getMessage(), "A tick failed")


class MainTest(unittest.IsolatedAsyncioTestCase):
    def make_env(self, settings=""):
        """A temporary HOME, and config.toml there with both providers switched off, plus settings."""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = tmp / "config" / "tokenoia" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(settings + "[claude]\nenabled = false\n[codex]\nenabled = false\n")
        return {"HOME": str(tmp), "XDG_CONFIG_HOME": str(tmp / "config"), "XDG_STATE_HOME": str(tmp / "state"),
                "XDG_RUNTIME_DIR": str(tmp / "runtime"), "PATH": ""}

    async def test_the_tray_and_notifications_open_the_dashboard(self):
        # No bus: the bus calls, the notifier, the opener and the tray are stand-ins. The start stops _main early.
        for settings, with_tray in (("", True), ('[tray]\nshow = "never"\n', False)):
            with self.subTest(with_tray=with_tray):
                env = self.make_env(settings)
                with (mock.patch.object(service_module.Gio, "bus_get_sync") as bus_get,
                      mock.patch.object(service_module.Gio, "bus_watch_name_on_connection"),
                      mock.patch.object(service_module.Gio, "bus_unwatch_name"),
                      mock.patch.object(service_module, "_own_name", mock.AsyncMock(return_value=True)),
                      mock.patch.object(service_module, "DBusNotifier") as notifier,
                      mock.patch.object(service_module, "DBusApi"),
                      mock.patch.object(service_module, "DashboardOpener") as opener,
                      mock.patch.object(service_module, "TrayItem") as tray_item,
                      mock.patch.object(Service, "start", side_effect=RuntimeError("stop here")),
                      mock.patch.object(Service, "close", new_callable=mock.AsyncMock)):
                    with self.assertRaisesRegex(RuntimeError, "stop here"):
                        await service_module._main(env)
                opener.assert_called_once_with(bus_get.return_value, env, notifier.return_value)
                [(_, on_action), _] = notifier.call_args
                on_action("offer:a1b2c3d4:72h", "default", "note-token")   # a click on a notification
                calls = [mock.call("note-token", explicit=False)]
                if with_tray:
                    tray_item.call_args.kwargs["on_dashboard"]("tray-token")
                    calls.append(mock.call("tray-token", explicit=True))
                else:
                    tray_item.assert_not_called()
                self.assertEqual(opener.return_value.open.call_args_list, calls)

    async def test_service_closed_when_its_start_fails(self):
        # No bus and no provider: the bus calls are stand-ins, and the config switches both providers off.
        env = self.make_env()
        with (mock.patch.object(service_module.Gio, "bus_get_sync"),
              mock.patch.object(service_module.Gio, "bus_watch_name_on_connection") as watch,
              mock.patch.object(service_module.Gio, "bus_unwatch_name") as unwatch,
              mock.patch.object(service_module, "_own_name", mock.AsyncMock(return_value=True)),
              mock.patch.object(service_module, "DBusNotifier"), mock.patch.object(service_module, "DBusApi"),
              mock.patch.object(service_module, "TrayItem") as tray_item,
              mock.patch.object(Service, "start", side_effect=RuntimeError("the start failed")),
              mock.patch.object(Service, "close", new_callable=mock.AsyncMock) as close):
            with self.assertRaisesRegex(RuntimeError, "the start failed"):
                await service_module._main(env)
        close.assert_awaited_once()
        tray_item.return_value.close.assert_called_once()
        unwatch.assert_called_once_with(watch.return_value)   # the watch of the GNOME Shell extension's name
