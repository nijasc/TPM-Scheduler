# nijasc-tpm

Keeps [TPM](https://github.com/IcyHenryT/TPM-rewrite) running around the clock on a Linux server:
it downloads and updates TPM, restarts it on a schedule, notices crashes, kicks, freezes and
sign-in prompts the moment they happen, tells you on Discord, and gives you a web dashboard to
watch and control everything.

One command installs it and walks you through the rest.

```bash
curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/install.sh | sudo bash
```

No `curl`? Use `wget -qO- https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/install.sh | sudo bash`.

> TPM automates gameplay on Hypixel SkyBlock. That is against Hypixel's rules and accounts get
> banned for it. This tool only looks after the TPM process; using it is at your own risk.

## Contents

- [What you get](#what-you-get)
- [Install](#install)
- [The guided setup](#the-guided-setup)
- [Everyday commands](#everyday-commands)
- [Web dashboard](#web-dashboard)
- [What it watches for](#what-it-watches-for)
- [Discord messages](#discord-messages)
- [Settings](#settings)
- [Files and folders](#files-and-folders)
- [Coming from TPM-Scheduler 1.x](#coming-from-tpm-scheduler-1x)
- [Security](#security)
- [Troubleshooting](#troubleshooting)
- [Development](#development)

## What you get

- **One-command install** on a bare server. The installer needs nothing but `bash`; it finds or
  installs a suitable Python by itself (`dnf`, `yum`, `apt`, `zypper`, `pacman`).
- **Guided setup** in the terminal or in the browser: account, Discord, schedule, service, first
  Microsoft sign-in.
- **TPM is downloaded for you** from its GitHub releases, checksum-verified, and kept up to date.
  If GitHub is unreachable, the copy on disk keeps running.
- **Real crash detection.** TPM runs directly under nijasc-tpm (no `screen`), so its exit status
  and every line it prints are seen immediately. See [what it watches for](#what-it-watches-for).
- **Discord alerts** that say what happened and what happens next, with times shown in your own
  time zone. The Microsoft sign-in code is posted too, so you can sign in from your phone.
- **Web dashboard**: live status, flip statistics, TPM's console (read and type), account and
  Coflnet management, all settings. Password protected, reachable through Cloudflare Tunnel.
- **A sandboxed service.** Installed as root, TPM runs as its own unprivileged user that can only
  write inside its folder.
- **No dependencies.** Pure Python standard library: no `pip`, no virtualenv, no Node, no build.

## Install

| How you run it | What happens |
| --- | --- |
| `… \| sudo bash` (or as root) | System-wide install in `/opt/nijasc-tpm`. The bot gets its own user (`nijasc-tpm`), its folder is `/var/lib/nijasc-tpm`, and it runs as a sandboxed systemd service that starts at boot. **Recommended.** |
| `… \| bash` as a normal user | Everything stays in your home folder (`~/nijasc-tpm`), with a systemd *user* service. |

Requirements: 64-bit Intel/AMD Linux (TPM is only published for x86_64) with glibc. Python 3.9 or
newer is installed for you if it is missing (on AlmaLinux/Rocky/RHEL 8 the installer picks
`python3.12`, `python3.11` or `python39`, because their default `python3` is 3.6).

Options go after `bash -s --`:

```bash
# set up only the dashboard, and do the rest in the browser
curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/install.sh | sudo bash -s -- --web

# no questions at all
curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/install.sh | sudo bash -s -- \
    --yes --ign YourName --webhook https://discord.com/api/webhooks/… --restart-every 6h

# install only, set up later with `nijasc-tpm setup`
curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/install.sh | sudo bash -s -- --no-setup
```

Prefer to read before you run? Clone the repository and start `./install.sh`; it installs from the
checkout instead of downloading.

## The guided setup

`nijasc-tpm setup` (started automatically by the installer) does this:

1. **Checks the machine** and shows where the bot will live and who runs it.
   It then asks whether to continue **here in the terminal** or **in the browser**.
2. **Account and TPM settings**: your Minecraft name (checked with Mojang, capitalisation fixed),
   Discord user ID and TPM's webhook. An existing `config.json5` in the current folder is offered
   for import, together with TPM's saved data and a saved Microsoft login.
3. **Alerts and restarts**: how often to restart TPM and where alerts go.
4. **Web dashboard**: on or off, its password, and how to reach it.
5. **Downloads TPM**.
6. **Installs and starts the service**.
7. **Watches the first login.** If Microsoft wants you to sign in, the link and code are shown
   right there (and on Discord, and in the dashboard).

Choosing **In the browser** shortens this to the dashboard and the service; you then open the
address it prints, log in with the password it shows, and fill in the rest on a set-up page.

Run the setup again whenever you like. It keeps what is there and only asks about what is missing.

## Everyday commands

| Command | What it does |
| --- | --- |
| `nijasc-tpm status` | What the bot is doing right now (`--json` for scripts) |
| `nijasc-tpm console` | TPM's live console. Type `/stats`, `/ping`, `chat hello`, `/cofl …`. Ctrl-C leaves; the bot keeps running |
| `nijasc-tpm logs -f` | Follow what TPM prints (`--scheduler` for nijasc-tpm's own log) |
| `nijasc-tpm pause 2h` | Take the bot offline, e.g. while you play on the account. Without a time: until `resume` |
| `nijasc-tpm resume` | Bring it back, also after it stopped itself because something needs you |
| `nijasc-tpm restart` | Restart TPM now. This is also how changed settings are applied |
| `nijasc-tpm send /stats` | Type one line into TPM's console |
| `nijasc-tpm config` | Show all settings. `config set KEY VALUE`, `config edit`, `config tpm` (TPM's own file) |
| `nijasc-tpm web` | Dashboard address and state. `web enable`, `web disable`, `web password`, `web tunnel` |
| `nijasc-tpm update` | Look for a new TPM version now |
| `nijasc-tpm test-webhook` | Send a test message to Discord |
| `nijasc-tpm doctor` | Check that everything is in order |
| `nijasc-tpm start` / `stop` | Start or stop the background service |
| `nijasc-tpm self-update` | Update nijasc-tpm itself |
| `nijasc-tpm uninstall` | Remove the service and the program. `--purge` also deletes the bot folder |

On a system-wide install, run them with `sudo`.

## Web dashboard

Turn it on during setup or later with `nijasc-tpm web enable`.

- **Overview**: state, account, uptime, time to the next planned restart; bought/sold today,
  buy speed, crashes and kicks; a 14-day chart; recent flips; Coflnet plan and connection.
- **Console**: TPM's live output with colours, and a box to type commands.
- **Accounts**: add or remove Minecraft accounts, Discord ID and webhooks, and the Coflnet
  session (replace it to reuse a linked account, or reset it).
- **TPM config**: every TPM setting as a form, or the whole file as text.
- **Settings**: restart schedule, alerts and the watchdog timings.
- Buttons for **restart**, **pause**, **resume** and **update**, and the Microsoft sign-in code
  when one is needed.

The look follows [shadcn/ui](https://ui.shadcn.com) (same design tokens and component shapes,
light and dark). It is plain HTML, CSS and JavaScript served by nijasc-tpm itself, so there is no
Node, no build step and nothing loaded from a CDN.

### Reaching it

The dashboard listens only on the server itself (`127.0.0.1:8717`). `nijasc-tpm web tunnel` makes
it reachable from outside through [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/):
`cloudflared` connects *out* to Cloudflare, so no port is opened and Cloudflare provides HTTPS.

| Choice | What you get | What you need |
| --- | --- | --- |
| **Quick link** | A random `https://….trycloudflare.com` address within seconds. It changes whenever the tunnel restarts; the new one is posted to Discord and shown by `nijasc-tpm web` | Nothing |
| **My own domain** | A fixed address such as `https://tpm.example.com`. You open one link, pick the domain, and the tunnel and DNS record are created for you | A domain on your Cloudflare account |
| **Tunnel token** | A tunnel you created in the Cloudflare dashboard; paste its token. Point its public hostname at `http://127.0.0.1:8717` | A Cloudflare Zero Trust tunnel |
| **No tunnel** | Local only. From your PC: `ssh -L 8717:127.0.0.1:8717 your-server`, then open `http://127.0.0.1:8717` | SSH |

`cloudflared` is downloaded from Cloudflare's GitHub releases (checksum-verified) into the bot
folder and run by nijasc-tpm; nothing is installed system-wide.

## What it watches for

TPM only says what is going on through what it prints, so nijasc-tpm reads every line.

| Situation | How it is noticed | What happens |
| --- | --- | --- |
| TPM crashes or exits | The process ends; exit code or signal is known | Restart after 5s, then 10s, 20s … up to `max_backoff`. Alert with the error and the last lines. A loud alert after 5 failures in a row |
| Kicked from Hypixel | TPM prints the kick but keeps running with a dead bot | Reconnect after `kick_restart_delay`. With several accounts, the others keep flipping until then |
| You log into the account yourself | The kick reason says so | Stay offline for `other_location_delay` so the bot does not kick you back. `pause` for longer |
| Possible ban | The kick reason mentions a ban | One more try to confirm. If the login is then refused: stop, alert, wait for `resume` |
| Login never completes | No "logged in" within `startup_timeout` (TPM prints nothing when a login is refused) | Restart, with a warning that grows louder if it keeps happening |
| TPM freezes | Nothing printed, and TPM's own log untouched, for `stall_timeout` | Restart |
| Microsoft sign-in needed | The sign-in library's two exact lines | Code shown in `status`, the dashboard and Discord. A new code replaces the old message instead of pinging again |
| TPM asks for a name | The prompt appears | Stop and point you to the setup, instead of hanging forever |
| A second copy of TPM | Another process running the same program in the bot folder | It is stopped before TPM starts |
| New TPM release | Checked before each start (at most every ten minutes) | Downloaded, verified, old version removed |

Lines written by other players in chat cannot trigger any of this: every pattern only matches
lines that TPM or its sign-in library print themselves.

If you use TPM's own `autoRotate`, planned restarts reset its timers and the login/freeze
watchdogs are switched off for that config (a resting bot looks idle). Consider
`nijasc-tpm config set restart_every off`.

## Discord messages

Alerts go to the same webhook as TPM's flips unless you set a separate one.

| Message | When |
| --- | --- |
| 🟢 Online / Back online | The bot logged in (after a crash, kick or freeze: with the downtime) |
| 🔄 Planned restart → Restarted | One message per planned restart, edited when the bot is back |
| 💥 TPM crashed | With exit code, error, last output and when it starts again |
| 🚨 TPM keeps failing | Five failures in a row (mentions you) |
| 👢 Kicked · 👤 Account in use elsewhere · ⚠️ Possible ban | With the reason and what happens next |
| ⛔ Stopped — needs you | Automatic restarts were stopped (mentions you) |
| 🔐 Microsoft sign-in needed → 🔓 Signed in | Link and code (mentions you) |
| ⌛ Login is taking too long · 🧊 TPM looked frozen | The watchdogs |
| ⬆️ TPM updated · 📡 Download failed | Updates |
| ⏸️ Paused · 🛑 Stopped · 🌐 Dashboard | Things you did, and the dashboard's address |

Planned-restart messages can be switched off (`notify_scheduled_restarts`); problems are always
reported. Mentions need your `discordID` and can be switched off (`ping_on_alert`).

## Settings

`nijasc-tpm config` shows them with explanations; change one with
`nijasc-tpm config set KEY VALUE` and apply with `nijasc-tpm restart`.
Times are written like `30s`, `5m`, `1h`, `1h30m`, or `off`.

| Setting | Default | Meaning |
| --- | --- | --- |
| `restart_every` | `1h` | Planned restart of TPM. `off` disables it |
| `auto_update` | `true` | Download new TPM releases before each start |
| `notifications` | `true` | Send Discord alerts |
| `webhook_url` | empty | Webhook for alerts. Empty = the one from TPM's `config.json5` |
| `webhook_username` | `nijasc-tpm` | Name shown on the alerts |
| `webhook_avatar_url` | empty | Picture shown on the alerts |
| `ping_on_alert` | `true` | Mention you when something needs you |
| `notify_scheduled_restarts` | `true` | Post a message for every planned restart |
| `startup_timeout` | `5m` | Restart if TPM has not logged in after this long |
| `stall_timeout` | `20m` | Restart if TPM prints nothing for this long while online |
| `kick_restart_delay` | `1m` | Wait before reconnecting after a kick |
| `other_location_delay` | `10m` | Stay offline when you log in elsewhere |
| `max_backoff` | `5m` | Longest wait between retries when TPM keeps failing |
| `stop_timeout` | `10s` | How long TPM gets to exit before it is killed |
| `tpm_log_retention_days` | `7` | TPM writes a new log file on every start; older ones are deleted. `0` keeps all |
| `command` | empty | Advanced: run this shell command instead of the managed TPM program |
| `web_enabled`, `web_port`, `web_bind` | `false`, `8717`, `127.0.0.1` | The dashboard |
| `tunnel`, `tunnel_hostname` | `off`, empty | Cloudflare Tunnel: `off`, `quick`, `domain` or `token` |

`command`, the dashboard and the tunnel can only be changed on the command line, never from the
browser. TPM's own settings (delays, relisting, skip, …) live in `config.json5`: edit them in the
dashboard or with `nijasc-tpm config tpm`.

## Files and folders

Everything that belongs to the bot is in one folder (`/var/lib/nijasc-tpm`, or `~/nijasc-tpm`
for a user install). Back up this folder and you have everything.

```
config.json5          TPM's settings (account, Discord, flipping)
nijasc-tpm.json       nijasc-tpm's settings
TPM-<version>-linux   the TPM program
logs/  SavedData/     written by TPM
.minecraft/           the saved Microsoft login (TPM runs with this folder as its home)
.cloudflared/         tunnel credentials, when you use your own domain
.nijasc-tpm/          control socket, logs, statistics, dashboard password hash, cloudflared
```

The program itself is in `/opt/nijasc-tpm` (or `~/.local/share/nijasc-tpm`), the command in
`/usr/local/bin/nijasc-tpm` (or `~/.local/bin`).

## Coming from TPM-Scheduler 1.x

Run the installer as root. The setup finds the old `tpm-scheduler` service, offers to take over
its `config.json5`, schedule, webhook, TPM's saved data and the saved Microsoft login, and removes
the old service. What changed:

- TPM no longer runs inside `screen`, and other `screen` sessions on the machine are left alone.
  Use `nijasc-tpm console` instead of `screen -r`.
- No more PyInstaller build and no `pip install`.
- `config.json` became `nijasc-tpm.json`; `cycle_duration` is now `restart_every`.
- The official TPM loader is not needed: nijasc-tpm downloads the same release itself and, unlike
  the loader, keeps going when GitHub cannot be reached.

## Security

- **TPM does not run as root.** A root install creates the user `nijasc-tpm`; the systemd unit
  adds `NoNewPrivileges`, a read-only system (`ProtectSystem=strict`, writable only in the bot
  folder), no access to `/home` and `/root`, and no capabilities. Root commands that touch the
  bot folder drop to that user first.
- **Downloads are verified**: HTTPS only, the release's SHA-256 from GitHub is checked, version
  names and addresses are validated before anything is written, and a failed update never
  replaces a working copy. This protects against damaged or tampered transfers; it cannot make
  TPM itself trustworthy. You are running a third-party program.
- **Secrets stay on the server.** Config, settings and logs are readable by the bot's user only.
  Webhook addresses, the Coflnet session and login tokens are masked in `status`, `config`, the
  dashboard and Discord messages.
- **The dashboard** has one password (stored as a PBKDF2 hash), an HttpOnly/SameSite cookie,
  refuses cross-site requests, locks the login after repeated wrong passwords, sends a strict
  Content-Security-Policy, and never lets the browser change the start command, its own exposure
  or the tunnel. Anyone who knows the password can type into TPM's console, so choose a good one
  (the generated one is). For another lock in front of it, put
  [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/) on the hostname.
- **Discord messages** cannot be abused to ping people or plant links: game text is only shown
  inside code blocks and mentions are restricted to your own ID.
- **The installer** downloads from this repository over HTTPS and unpacks only regular files of
  the program. As with any `curl | bash`, you are trusting this repository; clone and read it
  first if you prefer.

## Troubleshooting

`nijasc-tpm doctor` checks the usual suspects. Otherwise:

| Problem | Try |
| --- | --- |
| Nothing happens after setup | `nijasc-tpm status`, then `nijasc-tpm logs --scheduler` |
| "needs attention" | `status` says why. Fix it, then `nijasc-tpm resume` |
| TPM asks to sign in again and again | Sign in with the Microsoft account that **owns** the Minecraft account named in `igns` |
| Login keeps timing out | Hypixel down, or the account is banned. Look at `nijasc-tpm console` |
| Coflnet says "not linked" | Follow Coflnet's link in the console once; the session is then remembered |
| Service will not start | `journalctl -u nijasc-tpm -n 50` (user install: `journalctl --user -u nijasc-tpm -n 50`) |
| User install stops when you log out | `sudo loginctl enable-linger $USER` |
| `sudo nijasc-tpm: command not found` | Use `sudo /usr/local/bin/nijasc-tpm …` (some systems leave `/usr/local/bin` out of sudo's path) |
| Forgot the dashboard password | `nijasc-tpm web password` |
| Dashboard login is locked | Wait ten minutes, or restart the scheduler: `nijasc-tpm restart --service` |

## Development

```bash
git clone https://github.com/nijasc/TPM-Scheduler.git && cd TPM-Scheduler
./nijasc-tpm --home /tmp/bot setup      # run straight from the checkout
python3 -m unittest discover -s tests   # the test-suite (standard library only)
```

The tests run the real supervisor, CLI, guided setup and installer against stand-ins for TPM,
Discord, GitHub, `cloudflared` and `systemctl` (`tests/fake_*.py`, `tests/support.py`); they need
no network and no root.

```
install.sh              one-command installer
nijasc-tpm              entry point
nijasc_tpm/supervisor   runs TPM on a pseudo-terminal, decides when to restart
nijasc_tpm/detectors    what TPM's output means
nijasc_tpm/messages     the Discord messages      notifier, webhook: delivery
nijasc_tpm/updater      download and verify TPM   tunnel: cloudflared
nijasc_tpm/wizard       guided setup              service: systemd
nijasc_tpm/webapp       dashboard API             httpd: its small HTTP server    web/: the page
nijasc_tpm/cli          the command               control: socket between CLI and supervisor
```

## Credits and licence

nijasc-tpm started as a fork of [CoreClient TPM-Scheduler](https://github.com/CoreClientIO/TPM-Scheduler)
by NonNull and was rewritten from there. TPM is made by [IcyHenryT](https://github.com/IcyHenryT/TPM-rewrite).
This project is not affiliated with TPM, Coflnet, Cloudflare or Hypixel.

MIT, see [LICENSE](LICENSE).
