"""Command-line side of the dashboard: password, on/off, Cloudflare Tunnel."""

from __future__ import annotations

import contextlib
import getpass
import os
import secrets as secrets_mod
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from . import control, settings as settings_mod, tunnel, updater
from .paths import Paths
from .ui import UI, DownloadBar, NoInput
from .webapp import check_new_password, generate_password, hash_password


class WebSetupError(Exception):
    pass


# -- small helpers -----------------------------------------------------------


def reload_running(paths: Paths) -> Optional[Dict[str, Any]]:
    """Ask a running scheduler to apply dashboard/tunnel settings now."""
    try:
        return control.request(paths, "web-reload", timeout=30)
    except control.ControlError:
        return None


def local_url(settings: settings_mod.Settings) -> str:
    host = "127.0.0.1" if settings["web_bind"] in ("127.0.0.1", "0.0.0.0") else settings["web_bind"]
    return "http://%s:%d" % (host, int(settings["web_port"]))


def has_password(paths: Paths) -> bool:
    return bool(tunnel.load_secrets(paths).get("password"))


def set_password(paths: Paths, ui: UI, *, generate: Optional[bool] = None,
                 password: Optional[str] = None) -> Optional[str]:
    """Set the dashboard password. Returns it when it was generated (to show once)."""
    shown: Optional[str] = None
    if password is None:
        if generate is None and not ui.assume_yes:
            choice = ui.choose("Dashboard password", [
                ("Create a strong one for me", "recommended"),
                ("Type my own", "at least 10 characters")], 0)
            generate = choice == 0
        if generate or generate is None:
            password = shown = generate_password()
        else:
            for _ in range(5):
                try:
                    first = getpass.getpass("  New password: ")
                    second = getpass.getpass("  Repeat it:    ")
                except (EOFError, OSError):
                    raise NoInput("no terminal is available to type a password") from None
                if first != second:
                    ui.warn("The two passwords are different. Try again.")
                    continue
                try:
                    password = check_new_password(first)
                    break
                except ValueError as exc:
                    ui.warn(str(exc))
            if password is None:
                raise NoInput("no usable password was entered")
    else:
        password = check_new_password(password)
    # A new password is the lever that locks everything: sessions end with it (they are tied to
    # it), and passkeys go too. Whoever knew the old password could have added one of their own.
    kept = tunnel.load_secrets(paths).get("passkeys")
    tunnel.update_secrets(paths, password=hash_password(password), passkeys=None)
    if isinstance(kept, list) and kept:
        ui.note("The %d passkey%s that could sign in to the dashboard %s removed with the old password. "
                "Add them again under Settings." % (len(kept), "" if len(kept) == 1 else "s", "was" if len(kept) == 1 else "were"))
    return shown


def show_password(ui: UI, password: str) -> None:
    ui.blank()
    ui.box("Dashboard password (shown only once)", [
        password, "", "Keep it somewhere safe. Change it any time with:", "nijasc-tpm web password"], "cyan")
    ui.blank()


def enable(paths: Paths, ui: UI, *, port: Optional[int] = None, bind: Optional[str] = None) -> None:
    changes: Dict[str, Any] = {"web_enabled": True}
    if port is not None:
        changes["web_port"] = port
    if bind is not None:
        changes["web_bind"] = bind
    settings_mod.update(paths.settings, changes)
    if not has_password(paths):
        shown = set_password(paths, ui)
        if shown:
            show_password(ui, shown)


def disable(paths: Paths) -> None:
    settings_mod.update(paths.settings, {"web_enabled": False})


# -- cloudflared -------------------------------------------------------------


def _cloudflared(paths: Paths, ui: UI) -> str:
    bar = DownloadBar(ui, "cloudflared")
    try:
        binary = tunnel.ensure_cloudflared(paths, bar)
    except updater.UpdateError as exc:
        bar.done()
        raise WebSetupError("Could not download cloudflared: %s" % exc) from None
    bar.done()
    return str(binary)


def _identity() -> Dict[str, Any]:
    """When root is temporarily acting as the bot's user (see fsutil.as_user), make
    child processes become that user completely, so they cannot get root back."""
    if os.getuid() != os.geteuid():
        return {"user": os.geteuid(), "group": os.getegid()}
    return {}


def _run(paths: Paths, args: List[str], timeout: float = 120.0) -> Tuple[int, str]:
    try:
        done = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=tunnel.child_env(paths), cwd=str(paths.home), timeout=timeout,
            universal_newlines=True, errors="replace", **_identity())
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except OSError as exc:
        return 127, str(exc.strerror or exc)
    return done.returncode, (done.stdout or "").strip()


def _last_lines(text: str, count: int = 4) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines[-count:])[:500]


def _login(paths: Paths, ui: UI, binary: str) -> None:
    """`cloudflared tunnel login`: the user opens one link and picks the domain."""
    folder = tunnel.cloudflared_dir(paths)
    cert = folder / "cert.pem"
    if cert.exists():
        return
    try:
        proc = subprocess.Popen(
            [binary, "tunnel", "login"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env=tunnel.child_env(paths), cwd=str(paths.home),
            universal_newlines=True, errors="replace", **_identity())
    except OSError as exc:
        raise WebSetupError("Could not start cloudflared: %s" % (exc.strerror or exc)) from None
    output: List[str] = []
    found = {"url": ""}

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            output.append(line)
            if not found["url"]:
                found["url"] = tunnel.find_login_url("".join(output[-6:]))

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    shown = False
    deadline = time.monotonic() + 15 * 60
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if ui.unicode else "|/-\\"
    tick = 0
    try:
        while proc.poll() is None:
            if found["url"] and not shown:
                shown = True
                ui.blank()
                ui.box("One click: authorise your domain", [
                    "1. Open this link (on any device):", "", found["url"], "",
                    "2. Log in to Cloudflare and choose the domain to use."], "cyan")
                ui.blank()
            if time.monotonic() > deadline:
                proc.terminate()
                raise WebSetupError("Nobody authorised the domain within 15 minutes. Run this again when ready.")
            tick += 1
            ui.status_line("  %s Waiting for you to authorise the domain in the browser…"
                           % ui.style(frames[tick % len(frames)], "cyan"))
            time.sleep(0.3)
    except KeyboardInterrupt:
        proc.terminate()
        raise
    finally:
        ui.clear_status()
    thread.join(2)
    if proc.returncode != 0 or not cert.exists():
        raise WebSetupError("Cloudflare did not authorise the domain: %s" % _last_lines("".join(output)))
    with contextlib.suppress(OSError):
        os.chmod(str(cert), 0o600)
    ui.ok("Cloudflare authorised the domain")


def setup_domain(paths: Paths, ui: UI, hostname: Optional[str] = None) -> str:
    """Create a tunnel on the user's own domain. Returns the public URL."""
    def check_host(text: str) -> str:
        try:
            host = settings_mod.normalize("tunnel_hostname", text)
        except settings_mod.SettingError as exc:
            raise ValueError(str(exc).split(": ", 1)[-1]) from None
        if not host:
            raise ValueError("expected a name like tpm.example.com")
        return host

    current, _ = settings_mod.load(paths.settings)
    if hostname:
        host = check_host(hostname)
    else:
        host = ui.ask("Address for the dashboard", default=current["tunnel_hostname"] or None,
                      validate=check_host,
                      hint="A name under a domain that is on your Cloudflare account, e.g. tpm.example.com.\n"
                           "The DNS record is created for you.")
    binary = _cloudflared(paths, ui)
    folder = tunnel.cloudflared_dir(paths)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _login(paths, ui, binary)

    secrets = tunnel.load_secrets(paths)
    old_id = str(secrets.get("tunnel_id") or "")
    before = set(tunnel.credentials_files(paths))
    name = "nijasc-tpm-" + secrets_mod.token_hex(3)
    code, out = _run(paths, [binary, "tunnel", "create", name])
    created = sorted(set(tunnel.credentials_files(paths)) - before)
    if code != 0 or not created:
        raise WebSetupError("Could not create the tunnel: %s" % _last_lines(out))
    tunnel_id = created[0]
    with contextlib.suppress(OSError):
        os.chmod(str(folder / (tunnel_id + ".json")), 0o600)
    ui.ok("Created the tunnel %s" % name)

    code, out = _run(paths, [binary, "tunnel", "route", "dns", tunnel_id, host])
    if code != 0 and "already exists" in out.lower():
        if ui.confirm("%s already has a DNS record. Point it at this dashboard instead?" % host, True):
            code, out = _run(paths, [binary, "tunnel", "route", "dns", "--overwrite-dns", tunnel_id, host])
    if code != 0:
        _run(paths, [binary, "tunnel", "delete", "-f", tunnel_id])
        with contextlib.suppress(OSError):
            (folder / (tunnel_id + ".json")).unlink()
        raise WebSetupError(
            "Could not create the DNS record for %s: %s\nIs the domain on the Cloudflare account you "
            "authorised?" % (host, _last_lines(out)))
    ui.ok("Created the DNS record for %s" % host)

    if old_id and old_id != tunnel_id and tunnel.is_uuid(old_id):
        _run(paths, [binary, "tunnel", "delete", "-f", old_id])
        with contextlib.suppress(OSError):
            (folder / (old_id + ".json")).unlink()
    tunnel.update_secrets(paths, tunnel_id=tunnel_id, tunnel_name=name, tunnel_token=None)
    settings_mod.update(paths.settings, {"tunnel": "domain", "tunnel_hostname": host, "web_enabled": True})
    # The account-wide certificate was only needed to create the tunnel; running it
    # needs just the tunnel's own credentials file. Do not leave the big key around.
    with contextlib.suppress(OSError):
        (folder / "cert.pem").unlink()
    return "https://" + host


def setup_token(paths: Paths, ui: UI, token: Optional[str] = None, hostname: Optional[str] = None) -> str:
    def check_token(text: str) -> str:
        text = text.strip().split()[-1] if text.strip() else ""
        if not tunnel.valid_token(text):
            raise ValueError("That does not look like a tunnel token. Copy it from the Cloudflare "
                             "dashboard: Zero Trust > Networks > Tunnels > your tunnel.")
        return text

    current, _ = settings_mod.load(paths.settings)
    port = int(current["web_port"])
    if token:
        value = check_token(token)
    else:
        ui.note("Create a tunnel in the Cloudflare dashboard (Zero Trust > Networks > Tunnels) and give\n"
                "it a public hostname that points to the service  http://127.0.0.1:%d\n"
                "Then copy the tunnel's token (or the whole install command) and paste it here." % port)
        value = ui.ask("Tunnel token", validate=check_token)
    host = ""
    if hostname:
        host = settings_mod.normalize("tunnel_hostname", hostname)
    elif not ui.assume_yes:
        def optional_host(text: str) -> str:
            try:
                return settings_mod.normalize("tunnel_hostname", text)
            except settings_mod.SettingError as exc:
                raise ValueError(str(exc).split(": ", 1)[-1]) from None
        host = ui.ask("Public hostname you gave it (so links can be shown)", optional=True,
                      default=current["tunnel_hostname"] or None, validate=optional_host)
    _cloudflared(paths, ui)
    tunnel.update_secrets(paths, tunnel_token=value)
    settings_mod.update(paths.settings, {"tunnel": "token", "tunnel_hostname": host, "web_enabled": True})
    return "https://" + host if host else ""


def setup_quick(paths: Paths, ui: UI) -> None:
    _cloudflared(paths, ui)
    settings_mod.update(paths.settings, {"tunnel": "quick", "web_enabled": True})


def tunnel_off(paths: Paths) -> None:
    settings_mod.update(paths.settings, {"tunnel": "off"})


TUNNEL_CHOICES = [
    ("Quick link", "a random https://….trycloudflare.com address; works right away, changes on restart"),
    ("My own domain", "e.g. tpm.example.com; you authorise it with one click in the browser"),
    ("Cloudflare tunnel token", "for a tunnel you created in the Cloudflare dashboard"),
    ("No tunnel", "only reachable on this machine (or through an SSH tunnel)"),
]
TUNNEL_MODES = ["quick", "domain", "token", "off"]


def choose_tunnel(paths: Paths, ui: UI, mode: Optional[str] = None, *,
                  hostname: Optional[str] = None, token: Optional[str] = None) -> str:
    """Ask how the dashboard should be reachable and set it up. Returns the mode."""
    current, _ = settings_mod.load(paths.settings)
    if mode is None:
        default = TUNNEL_MODES.index(current["tunnel"]) if current["tunnel"] in TUNNEL_MODES else 0
        if current["tunnel"] == "off" and not ui.assume_yes:
            default = 0
        mode = TUNNEL_MODES[ui.choose("How do you want to reach the dashboard from outside?",
                                      TUNNEL_CHOICES, default)]
    if mode == "quick":
        setup_quick(paths, ui)
    elif mode == "domain":
        setup_domain(paths, ui, hostname)
    elif mode == "token":
        setup_token(paths, ui, token, hostname)
    else:
        tunnel_off(paths)
    return mode


def wait_for_tunnel(paths: Paths, ui: UI, timeout: float = 75.0) -> Dict[str, Any]:
    """Wait until a running scheduler reports the tunnel as up (or failed)."""
    deadline = time.monotonic() + timeout
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if ui.unicode else "|/-\\"
    tick = 0
    last: Dict[str, Any] = {}
    try:
        while time.monotonic() < deadline:
            try:
                status = control.status(paths)
            except control.ControlError:
                status = None
            if status is None:
                break
            last = status.get("tunnel") or {}
            if last.get("mode") == "off" or last.get("state") == "running":
                break
            if last.get("state") == "error" and time.monotonic() > deadline - timeout + 20:
                break
            tick += 1
            ui.status_line("  %s Connecting the tunnel…" % ui.style(frames[tick % len(frames)], "cyan"))
            time.sleep(0.4)
    finally:
        ui.clear_status()
    return last


def print_access(paths: Paths, ui: UI, *, password: Optional[str] = None) -> None:
    """Show where the dashboard is and how to get in."""
    settings, _ = settings_mod.load(paths.settings)
    try:
        status = control.status(paths)
    except control.ControlError:
        status = None
    tunnel_state = (status or {}).get("tunnel") or {}
    web = (status or {}).get("web") or {}
    rows: List[Tuple[str, str]] = []
    if not settings["web_enabled"]:
        ui.info("The dashboard is off. Turn it on with: nijasc-tpm web enable")
        return
    public = str(tunnel_state.get("url") or "")
    if settings["tunnel"] != "off":
        if public and tunnel_state.get("state") == "running":
            rows.append(("Open", ui.style(public, "bold", "cyan")))
        elif tunnel_state.get("error"):
            rows.append(("Tunnel", ui.style("problem: %s" % tunnel_state["error"], "red")))
        elif status is None:
            rows.append(("Tunnel", "starts with the scheduler (nijasc-tpm start)"))
        else:
            rows.append(("Tunnel", "connecting… check again with: nijasc-tpm web"))
    rows.append(("On this machine", local_url(settings)))
    if settings["tunnel"] == "off":
        rows.append(("From your PC", "ssh -L %d:127.0.0.1:%d <this server>   then open %s" % (
            int(settings["web_port"]), int(settings["web_port"]), local_url(settings))))
    if password:
        rows.append(("Password", ui.style(password, "bold")))
    elif not has_password(paths):
        rows.append(("Password", ui.style("not set: nijasc-tpm web password", "red")))
    else:
        rows.append(("Password", "the one you chose (reset: nijasc-tpm web password)"))
    if status is not None and web.get("error"):
        rows.append(("Problem", ui.style(str(web["error"]), "red")))
    ui.rows(rows)
    if settings["tunnel"] == "quick":
        ui.note("A quick link changes whenever the tunnel restarts; the new one is posted to your\n"
                "Discord alerts and shown by `nijasc-tpm web`. For a fixed address: nijasc-tpm web tunnel")
    if settings["web_bind"] != "127.0.0.1":
        ui.warn("web_bind is %s: the dashboard is reachable from the network without encryption."
                % settings["web_bind"])
