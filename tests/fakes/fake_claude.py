#!/usr/bin/env python3
"""A scripted stand-in for claude -p in stream-json mode, for the tests. Standard library only.

It replays the Phase 0 recordings in tests/fixtures/claude/. $FAKE_SCENARIO picks the behaviour (default ok). $FAKE_LOG
records, in order: at each spawn START, ARGV <json of sys.argv> (the whole list, script path first), CWD <path>,
ENV <json list of the watched variables it sees> and OWN_SESSION <true|false>; then every received line verbatim; EOF
when its stdin ends; SIGTERM when it gets one, after which it exits 0; and EXIT when it exits otherwise.

As the real claude does, it answers initialize with initialize_response.json, sends the system/init line
(system_init_safe_mode.jsonl) only with the first user message, answers /usage with the synthetic assistant line that
carries usage_report (usage_report_max.jsonl) and then the result line (usage_result.jsonl), and answers get_usage with
the get_usage_max.json envelope, under the request's own request_id. It exits on EOF.

Scenarios:
- ok: as above;
- no-usage-report: /usage gets the synthetic assistant line without a usage_report key, then the result;
- model-turn: /usage gets a real assistant line (a model name, non-zero tokens), then a result;
- null-report: /usage gets the synthetic line with usage_report null, then a result whose text is
  "API Error: 429 Too Many Requests";
- null-report-plain: /usage gets the synthetic line with usage_report null, then the recorded result;
- error-result: /usage gets an error result (is_error true) whose text names no known error;
- lockout: /usage gets an error result whose text is LOCKOUT, and get_usage an error answer with the same text;
- silent: answers initialize, then nothing;
- slow-start: answers initialize 0.5 s late;
- leaky-init: the init line lists one MCP server;
- leaky-initialize: the initialize reply lists one plugin command that isn't a built-in;
- hook: sends a hook_started system line right after the initialize reply;
- signed-out: the initialize reply's account block has no sign-in (no subscriptionType, no email), and get_usage
  answers like get_usage_unavailable.json;
- malformed: /usage's report has a row without a kind, and get_usage a utilization that isn't a number;
- no-limits: get_usage answers like get_usage_free_nulls.json (no window), and /usage's report has no rows;
- no-plan-limits: signed in, but get_usage answers like get_usage_unavailable.json (rate_limits_available false);
- exit-after-read: like ok, but exits 0 right after its first usage answer;
- no-safe-mode: when --safe-mode is among its arguments, exits 1 with "error: unknown option '--safe-mode'" on stderr;
  otherwise like ok;
- slow-exit: like ok, but on EOF sleeps 1 s, then exits 0;
- stubborn: like ok, but ignores EOF; on SIGTERM it logs SIGTERM and exits 0;
- ignores-sigterm: like stubborn, but on SIGTERM it logs SIGTERM and keeps running; it exits 0 once the file
  $FAKE_LOG.release exists.
"""
import atexit
import json
import os
import signal
import sys
import time
from pathlib import Path

SCENARIO = os.environ.get("FAKE_SCENARIO", "ok")
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "claude"
WATCHED = ("RUST_LOG", "RUST_BACKTRACE", "DEBUG", "ANTHROPIC_LOG", "CLAUDE_CONFIG_DIR")
LOCKOUT = "Claude usage rate limited until 3:14am"   # Phase 0 saw no rate limit, so there is no lockout.txt
MODEL_REPLY = "Your plan's rate limits aren't shown in this session."   # a reply, though it reads like an error
MODEL_TURN = {"type": "assistant", "message": {
    "id": "id-3", "model": "claude-opus-5-5", "role": "assistant", "type": "message", "stop_reason": "end_turn",
    "content": [{"type": "text", "text": MODEL_REPLY}],
    "usage": {"input_tokens": 1200, "output_tokens": 14, "cache_creation_input_tokens": 0,
              "cache_read_input_tokens": 0}}, "parent_tool_use_id": None, "session_id": "id-1", "uuid": "id-4"}


def log(text):
    with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
        f.write(text + "\n")


def send(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def fixture(name):
    """A fixture's JSON value, or for a .jsonl file the value of its first line."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8").splitlines()[0] if name.endswith(".jsonl")
                      else (FIXTURES / name).read_text(encoding="utf-8"))


def answer(request_id, envelope):
    """Send a recorded control_response envelope, under request_id."""
    envelope["response"]["request_id"] = request_id
    send(envelope)


def result(text, is_error=False, num_turns=0):
    line = fixture("usage_result.jsonl")
    line.update(result=text, is_error=is_error, num_turns=num_turns)
    return line


def on_control_request(message):
    request_id, subtype = message["request_id"], message["request"]["subtype"]
    if subtype == "initialize":
        if SCENARIO == "slow-start":
            time.sleep(0.5)
        envelope = fixture("initialize_response.json")
        inner = envelope["response"]["response"]
        if SCENARIO == "leaky-initialize":
            inner["commands"].append({"name": "plugin-1:command-1", "description": "A plugin command",
                                      "argumentHint": "", "builtin": False})
        elif SCENARIO == "signed-out":
            inner["account"] = {"tokenSource": "none", "apiProvider": "firstParty"}
        answer(request_id, envelope)
        if SCENARIO == "hook":
            send({"type": "system", "subtype": "hook_started", "hook_id": "id-6", "hook_name": "SessionStart:startup",
                  "session_id": "id-1"})
    elif subtype == "get_usage" and SCENARIO != "silent":
        if SCENARIO == "lockout":
            send({"type": "control_response", "response": {"subtype": "error", "request_id": request_id,
                                                           "error": LOCKOUT}})
            return
        recorded = {"signed-out": "get_usage_unavailable.json", "no-plan-limits": "get_usage_unavailable.json",
                    "no-limits": "get_usage_free_nulls.json"}
        envelope = fixture(recorded.get(SCENARIO, "get_usage_max.json"))
        if SCENARIO == "malformed":
            envelope["response"]["response"]["rate_limits"]["seven_day"]["utilization"] = "most of it"
        answer(request_id, envelope)
        if SCENARIO == "exit-after-read":
            sys.exit(0)


def on_user_message(first):
    if SCENARIO == "silent":
        return
    if first:
        init = fixture("system_init_safe_mode.jsonl")
        if SCENARIO == "leaky-init":
            init["mcp_servers"] = [{"name": "mcp-1", "status": "connected"}]
        send(init)
    if SCENARIO in ("lockout", "error-result"):
        send(result(LOCKOUT if SCENARIO == "lockout" else "Something went wrong while running the command.",
                    is_error=True))
        return
    if SCENARIO == "model-turn":
        send(MODEL_TURN)
        send(result(MODEL_REPLY, num_turns=1))
        return
    line = fixture("usage_report_max.jsonl")
    if SCENARIO == "no-usage-report":
        del line["usage_report"]
    elif SCENARIO in ("null-report", "null-report-plain"):
        line["usage_report"] = None
    elif SCENARIO == "malformed":
        del line["usage_report"]["rate_limits"]["limits"][0]["kind"]
    elif SCENARIO == "no-limits":
        line["usage_report"]["rate_limits"]["limits"] = []
    send(line)
    send(result("API Error: 429 Too Many Requests") if SCENARIO == "null-report" else fixture("usage_result.jsonl"))
    if SCENARIO == "exit-after-read":
        sys.exit(0)


def on_sigterm(signum, frame):
    log("SIGTERM")
    if SCENARIO != "ignores-sigterm":
        os._exit(0)


def main():
    signal.signal(signal.SIGTERM, on_sigterm)
    log("START")
    log("ARGV " + json.dumps(sys.argv))
    log("CWD " + os.getcwd())
    log("ENV " + json.dumps([name for name in WATCHED if name in os.environ]))
    log("OWN_SESSION " + json.dumps(os.getsid(0) == os.getpid()))
    atexit.register(log, "EXIT")   # os._exit, in the SIGTERM handler, skips it
    if SCENARIO == "no-safe-mode" and "--safe-mode" in sys.argv:
        sys.stderr.write("error: unknown option '--safe-mode'\n")
        sys.exit(1)
    users = 0   # the user messages received so far
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8").rstrip("\n")
        log(line)
        message = json.loads(line)
        if message.get("type") == "control_request":
            on_control_request(message)
        elif message.get("type") == "user":
            users += 1
            on_user_message(first=users == 1)
    log("EOF")
    if SCENARIO == "slow-exit":
        time.sleep(1)
    elif SCENARIO == "stubborn":
        while True:
            signal.pause()
    elif SCENARIO == "ignores-sigterm":
        release = Path(os.environ["FAKE_LOG"] + ".release")
        while not release.exists():
            time.sleep(0.05)


if __name__ == "__main__":
    main()
