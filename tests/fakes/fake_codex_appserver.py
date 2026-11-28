#!/usr/bin/env python3
"""A scripted stand-in for codex app-server, for the tests. Standard library only.

$FAKE_SCENARIO picks the behaviour (default ok). $FAKE_FIXTURE holds the account/rateLimits/read result, read again
for every such request. $FAKE_LOG records, in order: START and ARGV <json of sys.argv[1:]> at each spawn; every
received line verbatim; for each request (a line with an id and a method) RECV <id> <time.monotonic()> on arrival
and SENT <id> <time.monotonic()> once its answer is written; EOF when its stdin ends; and EXIT when it exits
normally, after any delayed answer. Like the real app-server, it sends a notification carrying a top-level
emittedAtMs before each initialize result and before each signed-in account/read result. It exits on EOF.

Scenarios:
- ok: initialize, account/read and account/rateLimits/read succeed; any other method gets -32601;
- reject-exclude: like ok, but a rateLimits/read carrying excludeResetCreditDetails gets -32602 naming that field;
- reject-exclude-long: like reject-exclude, but the message names the field past its 80th character;
- garbage-then-silent: answers initialize, then writes one non-JSON line per later request and never answers it;
- auth-401: like ok, but rateLimits/read gets -32603 with an HTTP 401 text that carries a URL and a body;
- not-signed-in: account/read returns a null account, and rateLimits/read gets -32600 (authentication required);
- no-method: answers initialize, then -32601 to every request;
- server-request: like ok, but before answering an account/read it sends its own request, with that request's id, and
  waits for the reply;
- slow: like ok, with every answer written 0.2 s late from a timer thread while the main loop keeps reading;
- exit-on-request: answers initialize, then exits 1 at the next request without answering it;
- stubborn: like ok, but ignores EOF; on SIGTERM it logs SIGTERM and exits 0.

The consume scenarios answer every method but account/rateLimitResetCredit/consume like ok. A consume gets:
- consume-reset, consume-nothing, consume-already, consume-no-credit: the outcome reset, nothingToReset,
  alreadyRedeemed or noCredit;
- consume-silent: no answer, ever;
- consume-odd: the outcome partial, which the schema doesn't have;
- slow-first-consume: for the first, reset from a 1 s timer thread while the main loop keeps reading; for any later
  one, alreadyRedeemed at once;
- consume-exit: no answer; the fake exits 1 instead;
- late-first-consume: for the first, nothingToReset 1.1 s late; for any later one, alreadyRedeemed 0.6 s late; both
  from timer threads, so that a client which retries after a 0.8 s timeout gets the first answer while it waits for
  the retry's;
- silent-first-nothing, silent-first-no-credit: for the first, no answer, ever; for any later one, nothingToReset or
  noCredit at once.
"""
import atexit
import json
import os
import signal
import sys
import threading
import time

SCENARIO = os.environ.get("FAKE_SCENARIO", "ok")
INITIALIZE = {"codexHome": "/tmp/codex", "platformFamily": "unix", "platformOs": "linux", "userAgent": "codex/0.164.0"}
# Shaped like tests/fixtures/codex/account_read_plus_recorded.json.
ACCOUNT = {"account": {"type": "chatgpt", "email": "user@example.com", "planType": "plus"}, "requiresOpenaiAuth": True}
NO_ACCOUNT = {"account": None, "requiresOpenaiAuth": True}
AUTH_401 = ("GET https://chatgpt.com/backend-api/wham/usage failed: 401; content-type=text/html; "
            "body=<html>secret</html>")
NOT_SIGNED_IN = "codex account authentication required to read rate limits"
REJECTIONS = {
    "reject-exclude": "Invalid params: unknown field `excludeResetCreditDetails`",
    "reject-exclude-long": ("Invalid request: failed to deserialize params for method account/rateLimits/read: "
                            "unknown field `excludeResetCreditDetails`, expected no fields"),
}
CONSUME = "account/rateLimitResetCredit/consume"
CONSUME_OUTCOMES = {"consume-reset": "reset", "consume-nothing": "nothingToReset", "consume-already": "alreadyRedeemed",
                    "consume-no-credit": "noCredit", "consume-odd": "partial"}
# (delay in seconds, outcome) for the first consume and for any later one; delay 0 answers at once, None never.
CONSUME_TIMING = {"slow-first-consume": ((1.0, "reset"), (0, "alreadyRedeemed")),
                  "late-first-consume": ((1.1, "nothingToReset"), (0.6, "alreadyRedeemed")),
                  "silent-first-nothing": ((None, None), (0, "nothingToReset")),
                  "silent-first-no-credit": ((None, None), (0, "noCredit"))}
CONSUME_SCENARIOS = {*CONSUME_OUTCOMES, *CONSUME_TIMING, "consume-silent", "consume-exit"}

_lock = threading.Lock()   # the main loop and the timer threads share stdout and the log


def log(text):
    with _lock, open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
        f.write(text + "\n")


def write(line):
    with _lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def send(message):
    write(json.dumps(message))


def notify(method, params):
    send({"method": method, "params": params, "emittedAtMs": int(time.time() * 1000)})


def answer(request, outcome=None):
    """Write the answer to request (a line with an id and a method) as the scenario says, or a consume result with
    outcome when one is given, then log SENT."""
    id_, method, params = request["id"], request["method"], request.get("params") or {}
    if outcome is not None:
        send({"id": id_, "result": {"outcome": outcome}})
    elif method == "initialize":
        notify("remoteControl/status/changed", {"status": "disabled"})
        send({"id": id_, "result": INITIALIZE})
    elif SCENARIO == "no-method" or method not in ("account/read", "account/rateLimits/read"):
        send({"id": id_, "error": {"code": -32601, "message": "Method not found"}})
    elif method == "account/read":
        if SCENARIO == "not-signed-in":
            send({"id": id_, "result": NO_ACCOUNT})
        else:
            notify("account/updated", {"authMode": "chatgpt", "planType": "plus"})
            send({"id": id_, "result": ACCOUNT})
    elif SCENARIO in REJECTIONS and "excludeResetCreditDetails" in params:
        send({"id": id_, "error": {"code": -32602, "message": REJECTIONS[SCENARIO]}})
    elif SCENARIO == "auth-401":
        send({"id": id_, "error": {"code": -32603, "message": AUTH_401}})
    elif SCENARIO == "not-signed-in":
        send({"id": id_, "error": {"code": -32600, "message": NOT_SIGNED_IN}})
    else:
        with open(os.environ["FAKE_FIXTURE"], encoding="utf-8") as f:
            send({"id": id_, "result": json.load(f)})
    log(f"SENT {id_} {time.monotonic()}")


def on_sigterm(signum, frame):
    with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:   # without the lock, which the main loop may hold
        f.write("SIGTERM\n")
    os._exit(0)


def main():
    log("START")
    log("ARGV " + json.dumps(sys.argv[1:]))
    atexit.register(log, "EXIT")   # atexit runs once the timer threads are done; os._exit skips it
    if SCENARIO == "stubborn":
        signal.signal(signal.SIGTERM, on_sigterm)
    waiting = None   # server-request: the account/read whose answer waits for the reply to the fake's own request
    consumes = 0     # the consumes received so far
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8").rstrip("\n")
        log(line)
        message = json.loads(line)
        if "method" not in message:   # a reply to the fake's own request
            if waiting is not None and message.get("id") == waiting["id"]:
                answer(waiting)
                waiting = None
            continue
        if "id" not in message:   # a notification, such as initialized
            continue
        log(f"RECV {message['id']} {time.monotonic()}")
        later = message["method"] != "initialize"
        if message["method"] == CONSUME and SCENARIO in CONSUME_SCENARIOS:
            consumes += 1
            if SCENARIO in CONSUME_OUTCOMES:
                answer(message, CONSUME_OUTCOMES[SCENARIO])
            elif SCENARIO == "consume-exit":
                sys.exit(1)
            elif SCENARIO in CONSUME_TIMING:
                delay, outcome = CONSUME_TIMING[SCENARIO][0 if consumes == 1 else 1]
                if delay:
                    threading.Timer(delay, answer, [message, outcome]).start()
                elif delay == 0:
                    answer(message, outcome)
            # consume-silent: never answered
        elif SCENARIO == "garbage-then-silent" and later:
            write("this line is not JSON")
        elif SCENARIO == "exit-on-request" and later:
            sys.exit(1)
        elif SCENARIO == "server-request" and message["method"] == "account/read":
            send({"id": message["id"], "method": "account/chatgptAuthTokens/refresh", "params": {}})
            waiting = message
        elif SCENARIO == "slow":
            threading.Timer(0.2, answer, [message]).start()
        else:
            answer(message)
    log("EOF")
    if SCENARIO == "stubborn":
        while True:
            signal.pause()


if __name__ == "__main__":
    main()
