#!/usr/bin/env python3
"""A stand-in for cloudflared, used by the test-suite.

It understands the handful of commands nijasc-tpm runs and prints what the
real program prints. Every call is recorded in fake-cloudflared.log (in the
working directory) so tests can check how it was invoked.
"""

import json
import os
import sys
import time
import uuid


def record(argv):
    entry = {"argv": argv, "token_in_env": bool(os.environ.get("TUNNEL_TOKEN")),
             "token_in_argv": any("tok" in arg.lower() and len(arg) > 40 for arg in argv),
             "home": os.environ.get("HOME"), "uid": os.getuid(), "euid": os.geteuid()}
    with open("fake-cloudflared.log", "a") as handle:
        handle.write(json.dumps(entry) + "\n")


def log(text):
    sys.stderr.write("2026-12-04T10:00:00Z INF %s\n" % text)
    sys.stderr.flush()


def forever():
    while True:
        time.sleep(3600)


def main():
    argv = sys.argv[1:]
    record(argv)
    folder = os.path.join(os.environ.get("HOME", "."), ".cloudflared")
    if argv[:1] != ["tunnel"]:
        sys.exit("fake cloudflared: unsupported %r" % argv)
    rest = [arg for arg in argv[1:] if arg != "--no-autoupdate"]

    if rest[:1] == ["login"]:
        if os.path.exists(os.path.join(folder, "cert.pem")):
            sys.exit("You have an existing certificate")
        print("Please open the following URL and log in with your Cloudflare account:\n")
        print("https://dash.cloudflare.com/argotunnel?aud=&callback=https%3A%2F%2Flogin.cloudflareaccess.org%2FFAKE\n")
        print("Leave cloudflared running to download the cert automatically.")
        sys.stdout.flush()
        for _ in range(600):
            if os.path.exists("approve-login"):
                os.makedirs(folder, exist_ok=True)
                with open(os.path.join(folder, "cert.pem"), "w") as handle:
                    handle.write("FAKE CERT")
                print("You have successfully logged in.")
                return
            if os.path.exists("deny-login"):
                sys.exit("login failed: access denied")
            time.sleep(0.05)
        sys.exit("timed out")

    if rest[:1] == ["create"]:
        if not os.path.exists(os.path.join(folder, "cert.pem")):
            sys.exit("Cannot determine default origin certificate path. No file cert.pem")
        tunnel_id = str(uuid.uuid4())
        with open(os.path.join(folder, tunnel_id + ".json"), "w") as handle:
            json.dump({"TunnelID": tunnel_id}, handle)
        print("Tunnel credentials written to %s/%s.json." % (folder, tunnel_id))
        print("Created tunnel %s with id %s" % (rest[1], tunnel_id))
        return

    if rest[:2] == ["route", "dns"]:
        overwrite = "--overwrite-dns" in rest
        if os.path.exists("dns-fails"):
            sys.exit("Failed to add route: code: 1003, reason: zone not found")
        if os.path.exists("dns-exists") and not overwrite:
            sys.exit("Failed to add route: code: 1003, reason: An A, AAAA, or CNAME record with that host already exists.")
        log("Added CNAME %s which will route to this tunnel" % rest[-1])
        return

    if rest[:1] == ["delete"]:
        return

    if "--url" in rest:
        if os.path.exists(os.path.join(folder, "config.yml")):
            sys.exit("quick tunnels are not available when a config.yml is present")
        log("Requesting new quick Tunnel on trycloudflare.com...")
        log("+--------------------------------------------------------------------------------------------+")
        log("|  Your quick Tunnel has been created! Visit it at (it may take some time to be reachable):  |")
        log("|  https://%s.trycloudflare.com                                           |" % os.environ.get("FAKE_QUICK_NAME", "quiet-river-fake-1234"))
        log("+--------------------------------------------------------------------------------------------+")
        if os.path.exists("tunnel-dies"):
            time.sleep(0.3)
            sys.exit("ERR lost connection to the edge")
        log("Registered tunnel connection connIndex=0")
        forever()

    if rest[-1:] == ["run"]:
        if "--config" in rest:
            config = open(rest[rest.index("--config") + 1]).read()
            with open("fake-cloudflared-config.yml", "w") as handle:
                handle.write(config)
        elif not os.environ.get("TUNNEL_TOKEN"):
            sys.exit("ERR no token")
        log("Starting tunnel")
        log("Registered tunnel connection connIndex=0 location=fra01 protocol=quic")
        forever()

    sys.exit("fake cloudflared: unsupported %r" % argv)


if __name__ == "__main__":
    main()
