#!/usr/bin/env python3
"""A stand-in for the TPM program, used by the test-suite.

It prints the same lines the real TPM prints (taken from TPM-rewrite's
source) and misbehaves on request. What it does is read from the file
``fake-scenario.txt`` in the working directory: one line per run, the last
line is reused for every further run. A line is a list of steps separated
by ``;``:

    try:Notch; in:Notch; chat          log in and keep chatting
    try:Notch; in:Notch; sleep:1; crash:TypeError: boom
    try:Notch; msa:ABCD1234; sleep:1; signedin; in:Notch; hang
    try:Notch; in:Notch; kick:Notch:You logged in from another location!; hang
"""

import json
import os
import signal
import subprocess
import sys
import time

GREY = "\x1b[0m\x1b[1m\x1b[90m"
RESET = "\x1b[0m"
MSA_INTRO = "[msa] First time signing in. Please authenticate now:"
MSA_LINE = (
    "To sign in, use a web browser to open the page https://www.microsoft.com/link "
    "and use the code %s or visit http://microsoft.com/link?otc=%s"
)


def out(text):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def logmc(text):
    out(GREY + text + RESET)


def next_scenario():
    path = "fake-scenario.txt"
    try:
        with open(path) as handle:
            lines = [line.strip() for line in handle if line.strip() and not line.startswith("#")]
    except OSError:
        return "try:Notch; in:Notch; chat"
    if not lines:
        return "hang"
    if len(lines) > 1:
        with open(path, "w") as handle:
            handle.write("\n".join(lines[1:]) + "\n")
    return lines[0]


def record_run(scenario):
    entry = {
        "pid": os.getpid(),
        "time": time.time(),
        "home": os.environ.get("HOME"),
        "cwd": os.getcwd(),
        "scenario": scenario,
        "tty": os.isatty(0),
        "sid_leader": os.getsid(0) == os.getpid(),
        "env_leak": sorted(k for k in os.environ if k.startswith(("NIJASC_TPM_", "NOTIFY_", "WATCHDOG_"))),
    }
    with open("fake-runs.log", "a") as handle:
        handle.write(json.dumps(entry) + "\n")


def main():
    scenario = next_scenario()
    record_run(scenario)
    for step in [part.strip() for part in scenario.split(";") if part.strip()]:
        name, _, arg = step.partition(":")
        if name == "try":
            logmc("Trying to log into %s" % arg)
        elif name == "in":
            logmc("\x1b[92m%s logged in!" % arg)
        elif name == "sleep":
            time.sleep(float(arg))
        elif name == "print":
            out(arg)
        elif name == "logmc":
            logmc(arg)
        elif name == "stats":
            ign, tps, lag = arg.split(":")
            logmc("\x1b[33m[\x1b[96mTPM\x1b[33m] \x1b[90mStats %s tps=%s lag=%s" % (ign, tps, lag))
        elif name == "kick":
            ign, _, reason = arg.partition(":")
            logmc("\x1b[33m[\x1b[96mTPM\x1b[33m] \x1b[91m%s kicked because %s :(" % (ign, reason))
        elif name == "msa":
            out(MSA_INTRO)
            out(MSA_LINE % (arg, arg))
        elif name == "signedin":
            out("[msa] Signed in with Microsoft")
        elif name == "crash":
            out("There was an error: %s" % arg)
            out("Stack trace Error: %s\n    at fake (fake.js:1:1)" % arg)
            time.sleep(0.05)
            sys.exit(1)
        elif name == "exit":
            sys.exit(int(arg or 0))
        elif name == "hang":
            while True:
                time.sleep(3600)
        elif name == "stubborn":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
            out("ignoring polite requests to stop")
            while True:
                time.sleep(3600)
        elif name == "prompt":
            sys.stdout.write("What's your minecraft name (caps matter): ")
            sys.stdout.flush()
            with open("/dev/tty", "rb", buffering=0) as tty:
                tty.read(1)
            while True:
                time.sleep(3600)
        elif name == "chat":
            count = 0
            while True:
                count += 1
                logmc("\x1b[37m[MVP+] Someone\x1b[97m: hello %d" % count)
                time.sleep(float(arg or 0.2))
        elif name == "echo":
            out("> ready for input")
            with open("/dev/tty", "r") as tty:
                for line in tty:
                    line = line.rstrip("\r\n")
                    out("got: %s" % line)
                    words = line.split()
                    if words[1:] == ["/nt", "screenshot"]:
                        # what the real TPM does with it: write down what is on the screen, now
                        os.makedirs("SavedData", exist_ok=True)
                        shot = {"v": 1, "name": words[0], "at": int(time.time()), "state": "", "health": 20, "food": 20, "held": 0,
                                "scoreboard": {"title": "SKYBLOCK", "lines": ["Purse: 5"]}, "chat": ["asked for"],
                                "bar": "taken on request", "window": None, "inventory": []}
                        with open("SavedData/screen-%s.json.tmp" % words[0], "w") as handle:
                            json.dump(shot, handle)
                        os.replace("SavedData/screen-%s.json.tmp" % words[0], "SavedData/screen-%s.json" % words[0])
        elif name == "cofl":
            # Coflnet as a bot meets it that nobody signed in for: it hands out a link, and answers
            # "/cofl verify" the way Coflnet's own code does (SkyModCommands, VerifyCommand.cs).
            # How far the owner is stands in the file fake-cofl.txt:
            #   (no file)   nobody signed in on Coflnet's website
            #   signed      somebody did; Coflnet does not know the Minecraft account as theirs yet
            #   verified    ... and it does
            who = arg or "Notch"
            link = "https://sky.coflnet.com/authmod?mcid=%s&conId=W25BxWMljQVrwAKc%%2bEv0Zk8%%3d" % who

            def owner():
                try:
                    with open("fake-cofl.txt") as handle:
                        return handle.read().strip()
                except OSError:
                    return ""

            def prompt():
                logmc("[Coflnet]:  Please click %s to login " % link)
                logmc(" Until you do you are using the free version which will make less profit and your settings won't be saved ")

            logmc("[TPM] Started cofl connection!")
            prompt()
            known = False       # whether this connection has taken the sign-in over
            with open("/dev/tty", "r") as tty:
                for line in tty:
                    line = line.rstrip("\r\n")
                    out("got: %s" % line)
                    if line.split()[-2:] != ["/cofl", "verify"]:
                        continue
                    if not known:
                        if not owner():
                            logmc("You are not logged in. Please log in first.")
                            prompt()
                            continue
                        known = True
                        logmc("[Coflnet]: Hello %s (own**********@****l.com) " % who)
                        logmc("You have PREMIUM PLUS until 2027-Jan-01 21:08 UTC")
                        logmc("Login completed, please rerun the last command")
                    elif owner() == "verified":
                        logmc("You are verified. You can chat with /fc <message>")
                    else:
                        logmc("[Coflnet]: You connected from an unknown account. Please verify that you are indeed %s by bidding 868 "
                              "on a random auction. Alternative create one ending in 868" % who)
                        logmc("[Coflnet]: You are not verified yet. Please follow the instructions above to verify your account.")
                        # what TPM's own verifier does with that (Verify.js), and Coflnet seeing the bid
                        time.sleep(0.2)
                        logmc("[TPM] Bid 868 coins for Coflnet's check. Coflnet needs up to a minute to notice.")
                        with open("fake-cofl.txt", "w") as handle:
                            handle.write("verified")
        elif name == "child":
            child = subprocess.Popen(["sleep", "300"])
            out("grandchild %d" % child.pid)
        elif name == "touchlog":
            os.makedirs("logs", exist_ok=True)
            end = time.time() + float(arg or 5)
            while time.time() < end:
                with open("logs/latest.log", "a") as handle:
                    handle.write("%d: debug noise\n" % (time.time() * 1000))
                time.sleep(0.2)
        elif name == "escape":
            # What a hostile chat message could try: clear screen, set title, clipboard.
            logmc("[Chat] evil: \x1b[2J\x1b]0;pwned\x07\x1b]52;c;ZXZpbA==\x07hi")
        else:
            out("fake_tpm: unknown step %r" % step)
    # Falling off the end behaves like a clean exit.


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
