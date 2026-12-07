# nijasc-tpm

Keeps TPM, a Hypixel SkyBlock auction flipper, running around the clock on a Linux server:
it downloads and updates TPM, restarts it on a schedule, notices crashes, kicks, freezes and
sign-in prompts the moment they happen, tells you on Discord, and gives you a web dashboard to
watch and control everything.

TPM itself lives in this repository too, in [`tpm/`](tpm/). It started as
[IcyHenryT/TPM-rewrite](https://github.com/IcyHenryT/TPM-rewrite), which is no longer updated,
and is maintained and released here. The original joins Hypixel as Minecraft 1.8.9, which
SkyBlock no longer accepts; the TPM built here joins as 26.3, the newest release.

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
- [Several accounts](#several-accounts)
- [Several servers](#several-servers)
- [What it watches for](#what-it-watches-for)
- [Discord messages](#discord-messages)
- [Settings](#settings)
- [Updating nijasc-tpm](#updating-nijasc-tpm)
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
- **TPM is downloaded for you** from this repository's releases (built from [`tpm/`](tpm/)),
  checksum-verified, and kept up to date. If GitHub is unreachable, the copy on disk keeps running.
- **Real crash detection.** TPM runs directly under nijasc-tpm (no `screen`), so its exit status
  and every line it prints are seen immediately. See [what it watches for](#what-it-watches-for).
- **Discord alerts** that say what happened and what happens next, with times shown in your own
  time zone. The Microsoft sign-in code is posted too, so you can sign in from your phone.
- **Web dashboard**: live status, flip statistics, a [leaderboard](#the-leaderboard) of the best
  flips, items and accounts, TPM's console (read and type), what the bot has on its screen,
  account and Coflnet management, all settings. Password protected, reachable through
  Cloudflare Tunnel.
- **Sell out on a button**: the bots stop buying and turn what they hold into coins, until
  everything is sold or the purses hold an amount you name. See [liquidate](#liquidate).
- **A report to show around**: what the bots earned as numbers and charts, on a page that needs
  no login and holds no account name, with a button that makes a PDF of it. Off until you
  switch it on. See [the public report](#the-public-report).
- **Several accounts**, each a bot of its own: its own TPM, settings, Coflnet link and
  statistics. What happens to one does not touch the others; the dashboard shows each one and
  all of them together. See [several accounts](#several-accounts).
  A fresh install is finished in the browser with a step-by-step wizard: Minecraft account,
  Discord, start, Microsoft sign-in, Coflnet link.
- **Several servers, one dashboard**: one server is the main, others are nodes (for example one
  small VPS per account). A new node is set up with one command that the dashboard writes for
  you; its accounts, consoles and sign-in codes then show on the main. See
  [several servers](#several-servers).
- **Updates itself.** New versions of nijasc-tpm are announced on the dashboard with their
  changelog and installed with one click (or `nijasc-tpm self-update`), checksum-verified.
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

The installer installs the newest [release](https://github.com/nijasc/TPM-Scheduler/releases) and
checks the download against the SHA-256 GitHub reports for it. `--ref main` installs the
development version instead.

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
address it prints, log in with the password it shows, and a wizard takes you through the rest:

1. **Account**: the Minecraft name (checked with Mojang).
2. **Discord**: your user ID, TPM's webhook and where alerts go. All optional.
3. **Schedule**: how often TPM is restarted. Then the bot is started.
4. **Start**: follows the download and the login. The Microsoft sign-in code is shown right there.
5. **Coflnet**: a button opens Coflnet's own sign-in page; the wizard notices when the bot is linked.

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
| `nijasc-tpm account` | The accounts. `account add NAME`, `account remove NAME`; see [several accounts](#several-accounts) |
| `nijasc-tpm node` | Several servers. `node invite` (on the main), `node join CODE`, `node remove NAME`, `node leave`; see [several servers](#several-servers) |
| `nijasc-tpm update` | Look for a new TPM version now |
| `nijasc-tpm test-webhook` | Send a test message to Discord |
| `nijasc-tpm doctor` | Check that everything is in order |
| `nijasc-tpm start` / `stop` | Start or stop the background service |
| `nijasc-tpm self-update` | Update nijasc-tpm itself to the newest release. `--check` only looks and shows the changelog |
| `nijasc-tpm uninstall` | Remove the service and the program. `--purge` also deletes the bot folder |

On a system-wide install, run them with `sudo`. With several accounts, `--account NAME` in front
of a command says which one it is for: `nijasc-tpm --account Steve pause 2h`.

## Web dashboard

Turn it on during setup or later with `nijasc-tpm web enable`.

The top row has six places; what belongs together shares one of them and is reached through a
small row below it.

- **Overview**: only what you look at every time. State, account and uptime with the buttons
  for pause, restart and **Update**, and [where the account is](#where-an-account-is) in the
  game; three numbers (purse, on auction, total), which say so when they are not of this
  moment ("as of 14:32, not online", "auctions not read yet"); **how long the
  bot flipped**, what that earned and what it makes per hour, over the line of its worth (see
  [flipping time](#flipping-time-and-profit-per-hour)); today in one
  line; the **inventory**, laid out as in the game, where pressing items chooses them for
  selling; and the latest flips with picture, price and profit (estimated when bought, real
  once sold), each linked to its auction on Coflnet.
- **Items**
  - *Items*: per account, the inventory and the account's own auctions (running, sold,
    expired), with buttons to sell items, to cut the price of an auction and to list expired
    auctions again. See [the Items tab](#the-items-tab).
  - *Liquidate*: sell out. The bots stop buying and turn what they hold into coins, until
    everything is sold or the purses hold an amount you name. See [liquidate](#liquidate).
- **Statistics**
  - *Flips*: bought and sold today, buy speed, crashes and kicks; worth over the last 2, 30 or
    90 days; what sales really earned today, in the last 7 and 30 days and per finder (see
    [how profit is counted](#how-profit-is-counted)); a 14-day chart; every recent flip with
    its target price.
  - *Network*: how fast everything between a flip and a purchase is, and which part holds the
    bot back. Four tiles (connection to Hypixel, Hypixel's server, this machine, Coflnet), each
    rated good, fair or slow with the bottleneck marked, and a chart per measure for the last
    two hours or the last day. See [what is measured](#what-the-network-tab-measures).
- **Leaderboard**: the best of what was flipped, for today, a week, a month or all time. The
  most profitable flips, the items flipped most and the ones that earned most, the best day,
  and with several accounts each account next to the others. See
  [the leaderboard](#the-leaderboard).
- **Console**
  - *Console*: TPM's live output with colours, and a box to type commands.
  - *Screenshots*: what the bot has on its screen, kept every quarter of an hour and whenever
    you press the button. See [screenshots](#screenshots).
- **Settings**
  - *General*: restart schedule, alerts, the watchdog timings, the tunnel,
    [passkeys](#passkeys), the [public report](#the-public-report), the installed version of
    nijasc-tpm with **Update everything**, and links.
  - *Accounts*: add or remove accounts; and per account its Minecraft name, Discord ID and
    webhooks, and the Coflnet session (replace it to reuse a linked account, or reset it).
  - *TPM config*: every TPM setting as a form, or the whole file as text.
  - *Coflnet*: connection, plan, the flip settings Coflnet uses, what became of the flips of
    the last hour, and which account has which plan. See [why no flips arrive](#why-no-flips-arrive)
    and [Coflnet plans](#coflnet-plans-across-accounts).
  - *Danger zone*: reset what was collected. See [resetting data](#resetting-data).
- Buttons for **restart**, **pause** and **resume**, and the Microsoft sign-in code when one is
  needed. **Update** does what `update.sh` does: it installs the newest nijasc-tpm if there is
  one and the newest TPM, and keeps every setting. Where the dashboard is not allowed to replace
  the program (a system-wide install without the update helper), it shows the command to run on
  the server instead, with a button that copies it.
- **Coflnet link**: when the bot is not linked to your Coflnet account, the Overview and the
  Accounts tab show a **Sign in to Coflnet** button. It opens Coflnet's own page with the link
  Coflnet handed to TPM; nothing is typed into the dashboard. *Get a sign-in link* asks Coflnet
  for a fresh one (the same as typing `/cofl login`). After you signed in there is nothing left
  to do: Coflnet does not always tell the bot that somebody signed in, so the bot asks
  (`/cofl verify`, every few seconds once the button was pressed, every minute otherwise),
  and asks once more when it is signed in, which makes Coflnet check whether it knows the
  Minecraft account as yours. If it does not, Coflnet names a small bid; TPM places it
  (`autoVerify` in the TPM config) and the bot asks again until Coflnet has seen it.
- **Update banner**: a new version of nijasc-tpm is announced at the top of every tab, with
  *What's new* (the changelog since your version) and *Update now*. See
  [Updating nijasc-tpm](#updating-nijasc-tpm).

The look follows [shadcn/ui](https://ui.shadcn.com) (same design tokens and component shapes,
light and dark). It is plain HTML, CSS and JavaScript served by nijasc-tpm itself, so there is no
Node, no build step and nothing loaded from a CDN.

**On a phone** the pages move to a bar at the bottom edge and the numbers and tables shrink to
fit. The dashboard can be **installed as an app**: in Chrome or Edge through *Install as app*
under Settings (or the browser's own install button), on an iPhone through *Share → Add to Home
Screen*. Installed, it opens without the browser's bars. A small service worker keeps a copy of
the page itself (HTML, script, stylesheet, icons) so that it opens at once and says so when the
server cannot be reached; it never stores anything the dashboard shows, and requests for data
bypass it entirely. Installing needs the page to be served over HTTPS, which the Cloudflare
Tunnel does.

### The Items tab

TPM writes down what it has every quarter of a minute, and the dashboard shows it:

| Shown | Where it comes from |
| --- | --- |
| Purse | The scoreboard |
| Inventory | The items the bot carries. Each gets Coflnet's price for it (looked up one at a time, kept for half an hour) |
| Auction house | The account's own auctions as *Manage Auctions* shows them. The bot looks after joining, every 30 minutes (`panelRefreshMinutes` in the TPM config, `0` = never by itself) and when you press **Refresh**; what it lists, sells and collects in between is added as it happens |
| Total worth | Where the account's coins are: the purse, the asking prices of the running and expired auctions, sold auctions not collected yet, the coins that are bid on auctions that are not claimed yet, and what the bot bought and has not listed yet, at what it cost. A coin that leaves the purse for one of those is not lost and does not look lost: the worth does not dip when the bot buys. It is what there would be if everything on the auction house sold as priced, not a promise. The rest of the inventory is shown with Coflnet's prices but is not part of the total: what lies there is not on offer |
| Flip settings | What Coflnet reports for the connection: minimum profit, finders, the lists and the rest |

The buttons type a command into TPM's console, the same you could type yourself:

| Button | Command | What the bot does |
| --- | --- | --- |
| Refresh | `/nt refresh` | Opens its auctions and writes down what is there |
| Relist expired | `/nt relist` | Collects every expired auction and lists the item again, at the price `relistMode` in the TPM config gives (as delivered: 97% of the old price) |
| Collect sold | `/nt collect` | Claims the coins of auctions that sold. The button is only there while coins wait: normally the bot collects a sale as it happens |
| Sell regularly (switch) | `/nt sell all`, every quarter of an hour | Lists everything in the inventory that can be sold, by itself. See [upkeep](#upkeep) |
| Sell chosen, Sell everything | `/nt sell <slot:id> …` | Lists each chosen inventory item as a buy-it-now auction at Coflnet's price for it at that moment |
| Cut (per auction) | `/nt cut <id>` | Takes that auction back and lists the item again cheaper, by the percentage under `priceCuts` in the TPM config |

What keeps this safe:

- **Nothing is listed without a price** from Coflnet of at least 500 coins.
- **Never listed:** stacks (Coflnet's price for a stack is not reliable enough), soulbound items,
  the SkyBlock menu, booster cookies, and every tag you put into `sellInventoryKeep` in the TPM
  config, for example `["HYPERION", "TERMINATOR"]`.
- **The item is checked again** before it is sold: the dashboard sends the slot and the item's
  id, and the bot leaves a slot alone that holds something else by then.
- **You are asked first**, with the list of items and their prices. Hypixel takes its listing fee
  for every auction, and an auction can only be taken back by cancelling it in the game.
- The bot does all of this **only while it is idle on its island**; flips go first. A menu that
  is not what it expects costs that one attempt: the bot closes it and carries on.
- What the bot answers appears on the tab ("Listing 3 items for 12,400,000 coins in total. Left
  alone: …") and in the console.

#### Auctions that do not sell

Next to each running auction the tab shows what the item cost (where the bot bought and listed
it itself) and a **Cut** button. A cut takes the auction back and lists the item again, 3%
cheaper as delivered. The question before it says the new price and what the item cost.

The bot can also do this by itself. It is off until you set it, in the TPM config under
`priceCuts`:

| Setting | As delivered | Meaning |
| --- | --- | --- |
| `afterHours` | `0` | Hours an auction waits for a buyer before its price is cut. `0` = never by itself |
| `percent` | `3` | How much cheaper each cut makes it |
| `maxCuts` | `3` | How often the price of one item is cut at most |
| `allowLoss` | `false` | `false`: never cut to a price at which the flip loses coins after Hypixel's fees, and leave items alone whose cost is not known |

Things to know before switching it on:

- **Every cut costs a listing fee**, because the item is listed anew (1% of the price, 2% from
  10M, 2.5% from 100M). Three cuts of 3% on a 50M item cost about 2.8M in fees on top of the
  4.4M the price went down. The profit figures count those fees.
- The floor is worked out per item: the price at which the sale still covers what the item
  cost and every fee paid for it. An auction that reached it keeps its price, and the Cut
  button says why.
- One auction at a time, a few minutes apart, and only while the bot is idle. If an auction
  does not come back to the inventory (it may just have sold), nothing is listed.
- A cut asked for by hand ignores the waiting time and the number of cuts, and may cut an item
  whose cost is not known. It still refuses a known loss unless `allowLoss` is set.

This needs a TPM newer than 2.3.0; with an older one the tab says so and the Overview shows no purse.

### Upkeep

TPM claims a sale when the game says so and lists what it buys. Where that fails (a restart in
between, a full inventory, a menu that did not open), things are left lying: coins of sold
auctions, items that wait in "View Bids", expired auctions, items that were bought and never
listed. So after every start of TPM, and every quarter of an hour from then on, each account
goes through one round, a step at a time with half a minute between them:

| Step | Command | What the bot does |
| --- | --- | --- |
| Collect | `/nt collect` | Claims the coins of auctions that sold, where some wait: all of them, one after the other if "Claim All" cannot be used because an auction has expired |
| Sell | `/nt sell bought` | Lists what the bot itself brought into the inventory and did not get to list: what it bought, claimed from its bids or took back from the auction house. First of all, because it makes room |
| Bids | `/nt bids` | Looks at "View Bids" and claims what has ended there, several in a row if they piled up. An item that was bought while the inventory was full waits there |
| Relist | `/nt relist` | Lists expired auctions again |
| Sell | as above | Once more: what was just claimed is listed in the same round |

A step that is not needed is left out, so a tidy account is only asked to look at its bids.
`nijasc-tpm config set upkeep false` switches all of it off.

Each step clicks through menus of the game, and the game changes its menus now and then. After
every step the bot says what it did or why it could not (the line under the account on the
Items tab). nijasc-tpm reads that: a step that fails twice in a row shows on the Overview as
"Claiming bids does not work for …", with the bot's own words, which name the menu it found
instead of the one it expected. The other steps go on meanwhile. That alert is how a change
in the game shows up; it goes away by itself once the step works again.

**Sell regularly** is a switch on each account's inventory (Items tab), with one above them for
all accounts at once. While it is on, every round lists *everything* in the inventory that can
be sold (`/nt sell all`), not only what the bot bought. The rules of [the Items tab](#the-items-tab)
hold: nothing without a price from Coflnet, no stacks, nothing soulbound, nothing on your
keep list. It is kept across restarts.

What "the bot itself brought into the inventory" means: TPM notes every item that arrives
right after a purchase, a claim or a delisting, with what it cost, and keeps that across
restarts. A purchase counts from the moment the game confirms it, also while its item is still
on its way or waits among the bids because the inventory was full: the coins are never
nowhere. Items that were in the inventory before this version are not on that list; press
*Sell all* once (or switch *Sell regularly* on) to clear them.

### The booster cookie

On its island the bot reaches the auction house and the bazaar through the cookie's buff.
TPM reads how long the cookie lasts when it starts and, new in this version, keeps an eye on
it while it runs: when less is left than `autoCookie` in the TPM config says (as delivered:
one hour) and the bot is idle, it buys the next one on the bazaar and eats it, unless a cookie
costs more than 20M or more than half the purse. A try that failed is repeated after half an
hour.

A bot whose cookie has run out cannot buy one by itself: the bazaar needs the buff too. The
Overview then says **Action required** on the account, as an alert and as a badge: buy a
cookie in the game, eat it and restart the bot (the alert has the button; TPM reads the cookie
when it starts). From then on it looks after the next ones again. An account whose
cookie ends within two days says when.

### Liquidate

For when you want the coins: **Liquidate** on the Overview opens a page (next to Items) that
turns what the accounts hold into coins in the purse.

**Before it starts** the page shows what that would raise:

| Figure | What it is |
| --- | --- |
| In the purses | The coins that are there already |
| Still to come | Running and expired auctions at what they ask, sold ones that wait to be collected, what the account bid on at what the item would sell for (Coflnet's price), and the inventories you chose at Coflnet's prices |
| End value | The two together: the purse if everything sells as priced |

Each account has a switch for taking part and one for **Sell inventory**, with the inventory
shown small next to it (what stays, such as the SkyBlock menu, soulbound items and stacks, is
faint). **Stop at** takes an amount such as `500m` or `1.5b`: selling out then ends as soon as
the purses of the accounts that take part hold that much together. Empty means: until
everything is sold.

**Once started**, every account that takes part goes through the same steps, again and again,
one at a time with a pause between them:

| Step | Command | What the bot does |
| --- | --- | --- |
| Hold | `/nt hold on` | Stops buying. Flips that arrive are let go. Nothing else happens before the bot says it is on hold |
| Collect | `/nt collect` | Claims the coins of auctions that sold |
| Relist | `/nt relist` | Takes expired auctions back and lists them again |
| Bids | `/nt bids` | Looks at what the account bid on and claims what has ended: an item that was won comes into the inventory, coins of a beaten bid come back |
| Sell | `/nt sell all` | Lists what lies in the inventory, where you chose that, with the rules of [the Items tab](#the-items-tab) |
| Refresh | `/nt refresh` | Looks at the auctions again, so that the numbers are current |

The page shows how far it is, what is left for each account and what was done. The inventory
switch can still be changed while it runs.

**It ends** when nothing is left to sell or to claim, or when the amount is reached; a Discord
message says so. The accounts then **stay on hold**: what was raised is not spent again until
you press **Flip again**, which lets them buy again. Auctions that are still listed stay listed.

Things to know:

- The hold is kept across planned restarts and across updates, and a bot on hold does not
  count as flipping: the time does not go into [profit per hour](#flipping-time-and-profit-per-hour).
- An account that is offline is waited for. An item Coflnet has no price for is not listed and
  does not keep the liquidation from ending.
- A bot that is on hold while nothing is selling out (the hold was typed into the console, or
  is left over) says so on the Overview, with a button **Buy again**.
- Nothing is sold below Coflnet's price to go faster. To sell faster, set
  [price cuts](#the-items-tab) in the TPM config: they keep working while it sells out.
- Hypixel takes its fee for every auction that is listed; the end value does not subtract it.
- Claiming bids and sold auctions clicks through menus that were written from how Hypixel
  lays them out, not from recordings. A menu that is not what was expected is left alone and
  the page says so; the step is tried again later.

### Flipping time and profit per hour

The card *Flipping* on the Overview answers one question: what does an hour of flipping earn?

| Figure | What it is |
| --- | --- |
| Flipping time | How long the bot was able to flip in the period: on its island (or in the hub, without a cookie), past its start-up, and connected to Coflnet. The lobby, the way to the island, restarts, pauses and kicks do not count. TPM says the moment this changes, so the time is exact and not an estimate from samples |
| Profit | What the account is worth at the end of the period minus what it was worth at the start. Worth is where its coins are: the purse, everything on the auction house at its asking price, the coins that are bid, and what the bot bought and has not listed yet at what it cost. So buying something or bidding on it changes nothing; listing it, at more than it cost, is where a profit first shows |
| Per hour | That profit divided by the flipping time between those two moments. Shown after ten minutes of flipping; before that one sale would read as millions per hour |

The line below is the worth from the start of the period to its end, with both marked.
*Today* starts at midnight, the other two periods seven and thirty days back.

Two things to know when reading it. The worth counts auctions at what they ask, so a profit is
partly a promise until the items sell (what sales really earned is under
[how profit is counted](#how-profit-is-counted)). And coins you move in or out of the account
yourself show up as profit or loss: the dashboard cannot tell them from flips.

The worth is only written down once TPM has read both the purse and the auction house. After
a start that takes a moment; until then the line simply has no new point, instead of one that
is too low by what was not read yet.

With several accounts and all of them shown, the time is how long at least one of them flipped
and the worth is that of all together. An account that is added later counts with what it had
when it was first written down, also before that: adding an account is not a profit.

To start over, with the next reading as the new starting point, reset *Worth and flipping
time* under [Settings > Danger zone](#resetting-data).

It needs the TPM that comes with this version; an older one counts as flipping whenever it is
online and connected to Coflnet.

### How profit is counted

Coflnet says what a flip is *expected* to earn. What it did earn is only known when the item
sells, and only if what it cost is still known by then. TPM therefore writes down what it paid
for every item it lists (`SavedData/ledger-<account>.json`), and when the item sells:

    profit = sale price − 1% that Hypixel keeps when coins above a million are collected
                        − every listing fee paid for the item (1%, 2% from 10M, 2.5% from 100M;
                          a second listing after an expiry or a price cut costs again)
                        − what the item cost

- In **Recent flips** a bold figure is such a real profit; a figure with ≈ in front is what was
  expected when the item was bought.
- The **Profit** card sums the real figures for today, the last 7 and the last 30 days, and per
  finder: sales, profit, profit per sale and how long items took to sell. A finder that loses
  coins there is one to switch off on Coflnet.
- Counted are items the bot bought and listed itself. An item you listed by hand, or one bought
  before this was built, sells without a known cost: it shows up as a sale, not as profit.
- A sale that happened while the bot was offline is counted when the bot collects its coins on
  the next start.

### The leaderboard

The **Leaderboard** tab ranks what the bot flipped. It counts the same sales as the Profit card
(items the bot bought and listed itself, with the profit [as above](#how-profit-is-counted)), and
keeps of them what a ranking needs.

- **The period** is chosen at the top: today, the last 7 or 30 days, or all time. Days are days
  of the server's calendar, as everywhere else.
- **Four figures:** the profit of the period with the number of sales and what one sale earned
  on average; the share of sales that earned more than the item cost; how long an item took to
  sell on average, with the quickest flip that made a profit; and the best day of the period
  (for today, where there is only one day: the return, profit divided by what the items cost).
- **Most profitable flips:** the ten sales that earned most, each with what the item cost, what
  it sold for, how long it took and when, linked to its auction on Coflnet. A loss is never in
  this list.
- **Items:** the ten items that were flipped most often, or (one press) the ten that earned
  most, with sales, profit, profit per sale and time to sell. One kind of item is one line,
  whatever reforge or stars the single ones had.
- **Accounts** (with more than one): every account over the same period, the one that earned
  most first, with sales, profit, profit per sale and its share of sales with a profit. The
  flips and items above are of all accounts together, or of the one chosen in the top bar.

Counting starts with the first sale after the version that brought the leaderboard was
installed (it begins with the sales that were still in the list of recent flips); where that is
later than the period reaches back, the page says since when. For all time the ten best flips
and up to 400 items are kept; for each of the last 30 days the ten best flips and up to 120
items, so a week or a month is put together from its days. Where more different items were
sold than that, the ones sold least are let go and the card says "more than" in front of their
number; the sums and the top of every list are not touched by it. What a day came to is kept
for two years, which is where the best day is found. Resetting the statistics starts the leaderboard
over as well.

### What the Network tab measures

| Measure | How | Says something about |
| --- | --- | --- |
| Ping to Hypixel | A Minecraft server-list ping to `mc.hypixel.net` every 30 seconds, the same one a Minecraft client sends for its server list | The connection |
| Server speed (TPS) | TPM compares the server's tick counter with real time and reports it every half minute. Needs the TPM built from this repository | Hypixel's server |
| TPM timer lag, CPU use, memory, load | TPM reports how late its own timers fire; the scheduler reads TPM's CPU time, the memory it holds and the machine's load | This machine |
| Coflnet | The time to open a secure connection to `sky.coflnet.com`; and, every ten minutes while one account is online, Coflnet's own answers to `/cofl ping` and `/cofl delay` (they appear in the console) | Coflnet |
| Buy speed | TPM's "Auction bought in … ms" lines | All of it together |

The verdict looks at the last ten minutes and uses the middle value of each measure, so a single
spike does not change it. Its limits are rules of thumb: a ping under 70 ms, 19.5 TPS or more,
timers less than 15 ms late and flips arriving within 80 ms without a Coflnet delay count as
good. Coflnet's free flip finder always counts as the bottleneck, because it gets flips later.
Memory holds nothing back and has no rating; its chart is there to show a line that only
climbs (see [planned restarts](#planned-restarts)).
`nijasc-tpm config set network_checks false` stops the checks of Hypixel and Coflnet.

### Screenshots

TPM has no graphics: it exchanges packets with the server and never draws anything. What a
player would have in front of them is all there as data, though, and that is what a screenshot
is here. TPM writes it down (scoreboard, chat, the line above the hotbar, the open menu with
its items, the hotbar, health and food) and the dashboard draws it the way the game lays it
out, with the game's colours.

*Console > Screenshots* shows the newest one and a library below it, by day and time. One is
kept by itself every quarter of an hour while the account is online (`screenshot_every`; `off`
keeps none by itself), and **Take screenshot** keeps one of this very moment. The newest 400
per account are kept, about four days; single ones can be deleted.

The pictures stay on the server and behind the dashboard's password. The chat on them is other
people's text and is only ever shown as text. It needs the TPM that comes with this version.

**Menus, for the checks.** The same page has a card that helps keep TPM working. Everything TPM
clicks through (the auction house, a purchase, claiming, relisting) was written from memory of
what those menus look like, and the checks that run before every release play them from the
same memory. A recording is a menu exactly as the game sent it. Switch *Record the menus the
bot opens* on, let the bot list, sell, collect and relist once (it stops recording by itself
after half an hour), and press **Download**: the archive holds every recording, with your own
name, the names of other players and the skin data of players' heads taken out, and the card
says which of the menus that matter are still missing. Unpacked into `tpm/test/menus/` of this repository, they are read by
the checks from then on. While a flip is being bought nothing is written in its way.

### Where an account is

Next to an account's state the Overview says where it is in the game right now:

| Shown | Where that is |
| --- | --- |
| Private Island | On its own island, where it flips with a booster cookie |
| Hub | In the hub, where it flips without a cookie. The tooltip has the area ("Village") |
| Visiting an island | On somebody else's island (`visitFriend`) |
| Any other name | Elsewhere in SkyBlock, as the game calls the area |
| Lobby, Limbo | Not in SkyBlock, and so not flipping; in the colour of a warning. TPM goes back by itself: this is what to look for when an account is "online" and buys nothing |

It is read off the scoreboard TPM writes down every quarter of a minute for the
[screenshots](#screenshots), so it can be that much behind. SkyBlock's scoreboard has a line
with the area, a lobby has a scoreboard of its own, and limbo has none and says so in the chat.
Where none of that is there (between two servers, or not in the game) nothing is shown.

### Why no flips arrive

A bot can be online for an hour and buy nothing. *Settings > Coflnet* has the numbers that say
why, for the last hour:

| Row | What it counts |
| --- | --- |
| Sent by Coflnet | Flips that passed your settings and reached the bot |
| Blocked by your settings | Coflnet's own count of flips it found and your filters, blacklist or minimum profit kept back |
| Bought | Purchases |
| Somebody else was faster | The auction was gone when the bot opened it. The [Network tab](#what-the-network-tab-measures) says what holds the bot back |
| Came while the bot was busy | It was listing, collecting or in a menu; such a flip is tried afterwards and is mostly gone by then |
| Came while it was on its way | Not on its island yet, or still getting ready after a start |
| Not enough coins | The purse was too small for the price |

The last three only show when they are not zero. When nothing was bought, a sentence below
says what the numbers mean ("your settings blocked every one of them"). Everything is counted
from lines TPM, Coflnet and the game print anyway: nothing is asked of the bot for it. The count
is kept in memory and starts over with the scheduler; until an hour has passed the card says how
many minutes it covers.

### Coflnet plans across accounts

A paid Coflnet plan belongs to your Coflnet account, not to a Minecraft account. It covers one
Minecraft account at a time; further accounts get a plan through *slots* that you buy on
Coflnet and assign to one account each (older purchases are *licenses*, which work the same
way). Coflnet has no page for moving these around: it is done with commands in the game.

*Settings > Coflnet > Plans* does it for you. **Read from Coflnet** lets the bot ask
(`/cofl licenses list` and `/cofl licenses slots`; the questions show up in the console), and
every account of the scheduler appears in a row with its skin, its plan and how it is covered:
by the account plan, by a slot or by a license.

| Button | What the bot sends | What it does |
| --- | --- | --- |
| Use account plan | `/cofl licenses default <name>` | Your own plan is used on that account from now on |
| Assign slot N | `/cofl licenses slots <N> <name>` | A free slot goes to that account |
| Release slot | `/cofl licenses slots <N> clear` | The slot is free for another account |
| Update end dates | `/cofl licenses refresh` | Coflnet reads the end dates again |

Each asks before it does anything, and what Coflnet answered is shown word for word under the
list. Buying and extending stay on Coflnet's own page, which the card links to. It needs a bot
that is running and signed in to Coflnet.

This was written from Coflnet's published code and tested against a stand-in for it. If Coflnet
words an answer differently one day, the list may stay empty, but the answer itself is still
shown, and the commands work in the console as before.

### The public report

Something to show around: `https://<your dashboard>/public`, a page that needs no login.
Switch it on under *Settings > Public report* (or `nijasc-tpm config set public_report true`);
the card shows the address. Until then the page does not exist.

On it, for today, the last 7 or the last 30 days: profit, profit per hour, flipping time and
the number of flips; the worth as a line; flips per day; and one row per account with its
worth, profit, profit per hour, flipping time and Hypixel rank. **Export PDF** prints the page,
which every browser can do into a PDF file.

What it never holds, because the server does not send it to that page:

- **Names.** An account is a number, in the order of what it earned. Where its name would
  stand there is a black bar, and the bar is an empty box: there is no text under it, on the
  screen or in the PDF. The face next to it is drawn from that number and is nobody's skin.
- **Items, single flips, auctions and the times of purchases.** The auction house is public: an
  item bought at a known price in a known minute leads straight to its buyer.
- **Exact amounts.** Coins are rounded to three digits that count (166,612,384 becomes
  167,000,000).
- **Exact counts.** How many flips were bought and sold on a day is rounded too (37 becomes
  35, 137 becomes 140), and there is no count per account: thirty days of exact numbers are a
  pattern somebody could look for in the auction house's history.
- The host's name, the console, settings, and everything else of the dashboard: all of that
  still needs the password.

The rank is read by TPM off the account's own name tag on its way through the lobby; it shows
up after the first start with the TPM that comes with this version.

### Resetting data

*Settings > Danger zone* forgets what was collected, without stopping the bot.

| Reset | What goes | Afterwards |
| --- | --- | --- |
| Statistics | Flips bought and sold, profit, the finders, the list of recent flips, the leaderboard | Counting starts again from now |
| Worth and flipping time | The line of the worth, the flipping time, profit per hour | The next reading of purse and auction house is the new starting point |
| Network measurements | What the Network tab shows | Measuring goes on |
| Screenshots | Every picture in the library | The next one is taken as usual |

Each asks once. With several accounts it is the account that is shown. **Reset all data** does
all four for every account and asks for the dashboard password again. Settings, accounts,
sign-ins and log files are not touched by any of it.

### Several accounts

Every account is a bot of its own. It has its own folder, its own TPM process, its own TPM
config, Coflnet session and saved Microsoft login, its own console, statistics and restarts.
A crash, a kick, a pause or a ban of one account does nothing to the others. What the accounts
share is nijasc-tpm itself: its settings (restart schedule, alerts, timings), the dashboard, the
tunnel and the one downloaded TPM program.

**Adding one:** in the dashboard under *Settings > Accounts*, type the Minecraft name and press
*Add account*; or on the server `nijasc-tpm account add NAME`. The new account starts with the
TPM settings of an existing one (as itself, and with a Coflnet session of its own), or with
TPM's defaults. Its TPM starts at once and asks for its Microsoft sign-in; the code appears on
the Overview. Coflnet has to be linked for it as well, and a paid Coflnet plan covers the
accounts Coflnet says it covers: that is decided on Coflnet's side.

**Looking at them:** with more than one account the top bar of the dashboard gets a switch.

- *All accounts*: the Overview shows what they have together (purse, on auction, total), and
  every account in a row with its skin, its state, where it is in the game, what it is worth
  and what it earned today, with buttons to pause or restart that one. Items, Statistics and
  the Leaderboard show all accounts too.
- *One account*: every page is about that account alone, as it always was.

**Removing one:** *Settings > Accounts > Remove*, or `nijasc-tpm account remove NAME`. Its TPM is
stopped and its folder is deleted: its settings, its saved login, its statistics. This cannot
be undone.

Each TPM takes a few hundred megabytes of memory; sixteen accounts is the most one scheduler
looks after. An install from before this existed keeps working unchanged: its account is
simply the first one.

### Reaching it

The dashboard listens only on the server itself (`127.0.0.1:8717`). A
[Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/)
makes it reachable from outside: `cloudflared` connects *out* to Cloudflare, so no port is opened
and Cloudflare provides HTTPS. Choose how under **Settings > Reaching the dashboard**, or on the
server with `nijasc-tpm web tunnel`:

| Choice | What you get | What you need |
| --- | --- | --- |
| **Quick link** | A random `https://….trycloudflare.com` address within seconds. It changes whenever the tunnel restarts; the new one is posted to Discord and shown by `nijasc-tpm web` | Nothing |
| **My own domain** | A fixed address such as `https://tpm.example.com`. You open one link, pick the domain, and the tunnel and DNS record are created for you | A domain on your Cloudflare account |
| **Tunnel token** | A tunnel you created in the Cloudflare dashboard; paste its token. Point its public hostname at `http://127.0.0.1:8717` | A Cloudflare Zero Trust tunnel |
| **No tunnel** | Local only. From your PC: `ssh -L 8717:127.0.0.1:8717 your-server`, then open `http://127.0.0.1:8717` | SSH |

`cloudflared` is downloaded from Cloudflare's GitHub releases (checksum-verified) into the bot
folder and run by nijasc-tpm; nothing is installed system-wide.

For **My own domain** in the browser: type the address, press *Apply*, open the Cloudflare link
that appears and pick the domain. The tunnel and the DNS record are then created for you.
Changing the tunnel while you are looking at the dashboard *through* it cuts that connection, so
the page asks first; the new address is posted to your Discord alerts and shown by
`nijasc-tpm web` on the server.

### Passkeys

Instead of typing the password you can sign in with a fingerprint, a face, the PIN of your
computer or a security key. Under **Settings > Passkeys** press *Add a passkey*, give it a name,
type the dashboard password once more, and confirm on the device. From then on the sign-in form
has a second button, *Sign in with a passkey*.

- A passkey works at the address it was added at and nowhere else. That is what makes it safe
  against a look-alike page, and it means that a quick tunnel link (which changes with every
  restart of the tunnel) is a poor place for one: use your own domain, or `http://localhost`
  on the server.
- Browsers only offer passkeys over https, or on the machine itself as `http://localhost`.
  Under an address that is a number (`http://127.0.0.1:8717`) there are none.
- The device has to check who you are (fingerprint, face or PIN). A security key without a PIN
  is refused.
- The password stays, and still signs in. Setting a new one (`nijasc-tpm web password`) removes
  every passkey along with every session: whoever knew the old password could have added one.
- Up to ten passkeys; each shows when it was added and last used, and can be removed there.
  A wrong passkey counts towards the sign-in lock like a wrong password.

Nothing is installed for it: the signatures (ECDSA P-256 and RSA, which covers phones, computers
and security keys) are checked by nijasc-tpm itself, and its tests check that against OpenSSL.

## Several servers

One server can show and steer the bots of others. It is then the **main**; the others are its
**nodes**. Every node is a whole nijasc-tpm of its own: it runs its own accounts, restarts them,
watches them and keeps their statistics, and goes on doing so when the main is down. What the
main adds is one place to look at all of them.

**Adding a node.** On the main's dashboard: *Overview > Nodes > Add a node*. It writes a command
to run on the new server, for example a fresh VPS:

```bash
curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/install.sh | sudo bash -s -- --join ntj1-…
```

That installs nijasc-tpm, joins the main and starts the service; nothing is asked. Add
`--ign Name` to set up its Minecraft account right away, or add it afterwards on the main
(*Add account* on the node's card). The Microsoft sign-in code then shows on the main, and on
the main's Discord. The same from the main's command line: `nijasc-tpm node invite`. A server
that has nijasc-tpm already joins with `nijasc-tpm node join CODE`.

**What the main shows** under *Overview > Nodes*: every node, whether it reports, its host and
version, and each of its accounts with its state, worth and sales, its sign-in code or Coflnet
link when one is needed, and buttons to pause, resume, restart, open its console, type into it,
remove it, and update nijasc-tpm on that node. A node that stops reporting is marked, and
posted to Discord after three minutes; so is its return.

**Discord.** A node with no webhook of its own has the main post its messages, with the main's
webhook. Give a node a webhook (`nijasc-tpm config set webhook_url …` there) and it posts by itself.

**What a node needs.** Nothing but a way out to the main. The node calls the main, never the other
way round, so a node opens no port and needs no domain. The main needs an address the nodes can
reach:

| The main is reached through | Nodes use |
| --- | --- |
| The tunnel on your own domain (*My own domain* or *Tunnel token*) | `https://tpm.example.com`, by itself |
| A private network (WireGuard, Tailscale, a provider's private LAN) | `nijasc-tpm config set node_url http://10.0.0.2:8717` and `web_bind 0.0.0.0` on the main |

A quick tunnel link does not do: it changes whenever the tunnel restarts, and the nodes would
lose the main. Plain `http://` is only accepted to an address of a private network.

**Removing one.** *Remove* on its card, or `nijasc-tpm node remove NAME` on the main. Its bots keep
running; it just can no longer report. On the node, `nijasc-tpm node leave` forgets the main
(and tells it, if it can).

**How they talk.** A node sends one request every few seconds: what its accounts do, its console
lines since the last one, the answers to what it was asked and the Discord messages it passes
on. The main holds the request for up to five seconds and answers as soon as it has something
for that node, so a press on the dashboard reaches a node within a moment. Joining trades a
join code (one use, one hour, kept on the main only as a hash) for a secret of the node's own
(also kept on the main only as a hash). See [security](#security) for what each side may do.

## What it watches for

TPM only says what is going on through what it prints, so nijasc-tpm reads every line.

| Situation | How it is noticed | What happens |
| --- | --- | --- |
| TPM crashes or exits | The process ends; exit code or signal is known | Restart after 5s, then 10s, 20s … up to `max_backoff`. Alert with the error and the last lines. A loud alert after 5 failures in a row |
| Kicked from Hypixel | TPM prints the kick but keeps running with a dead bot | Reconnect after `kick_restart_delay`. Other accounts are not touched |
| You log into the account yourself | The kick reason says so | Stay offline for `other_location_delay` so the bot does not kick you back. `pause` for longer |
| Possible ban | The kick reason mentions a ban | One more try to confirm. If the login is then refused: stop, alert, wait for `resume` |
| Login never completes | No "logged in" within `startup_timeout` (TPM prints nothing when a login is refused) | Restart, with a warning that grows louder if it keeps happening |
| TPM freezes | Nothing printed, and TPM's own log untouched, for `stall_timeout` | Restart |
| Online, but not flipping | TPM says whenever it starts or stops being able to flip (on its island and connected to Coflnet). Not able to for `idle_timeout`, and neither on hold nor without a booster cookie | Restart, and an alert. If that does not help, again at most once an hour |
| TPM's memory grows | The memory its process holds is read every half minute. More than `memory_limit` (or than half of the machine's memory) once it has run for an hour | Restart, and an alert with both numbers |
| Hypixel wants a newer Minecraft | Hypixel's own line `You must be using Minecraft Version … or later to play SkyBlock!` (TPM is sent back to the lobby again and again while still looking "online") | TPM is stopped, because restarting cannot fix it. One alert. Every 30 minutes nijasc-tpm looks for a new TPM release and starts it by itself; `resume` tries again at once |
| Microsoft sign-in needed | The sign-in library's two exact lines | Code shown in `status`, the dashboard and Discord. A new code replaces the old message instead of pinging again |
| Coflnet not linked | Coflnet's own `Please click … to login` line | The link becomes a button on the dashboard. Only Coflnet's own sign-in page is ever offered. While the link is out the bot asks Coflnet whether somebody signed in, and has the account verified once somebody did |
| TPM asks for a name | The prompt appears | Stop and point you to the setup, instead of hanging forever |
| A second copy of TPM | Another process running the same program in the bot folder | It is stopped before TPM starts |
| New TPM release | Checked before each start (at most every ten minutes). TPM is built from `tpm/` and attached to every release of this repository; until a release has such a build, the last release of the original TPM is used | Downloaded, verified, old version removed |

Lines written by other players in chat cannot trigger any of this: every pattern only matches
lines that TPM or its sign-in library print themselves.

If you use TPM's own `autoRotate`, planned restarts reset its timers and the watchdogs for a
login that never completes, a freeze and a bot that does not flip are switched off for that
config (a resting bot looks idle). Consider `nijasc-tpm config set restart_every off`.

### Planned restarts

TPM is restarted every six hours (`restart_every`). Until 2.25 it was every hour. A restart
costs about a minute of flipping: the bot logs in again, goes back to its island and runs its
start-up checks. At one an hour that was about 2% of all flipping time.

What the hourly restart was good for is that it ended whatever state the bot had got itself
into, within the hour, without anybody knowing which state that was. Those states are now
looked for instead, and a restart follows when one is found:

- **TPM says nothing** for `stall_timeout` (20 minutes): it froze.
- **TPM is online and cannot flip** for `idle_timeout` (15 minutes): it is not on its island, or
  not connected to Coflnet. A bot that is on hold (a [liquidation](#liquidate)) or has no
  [booster cookie](#the-booster-cookie) does not flip for a reason a restart cannot change,
  and is left alone.
- **TPM's memory grows** past `memory_limit` (1500 MB, and never more than half of what the
  machine has): a program that leaks memory gets it back only by starting anew. The Network
  tab draws the memory TPM holds over the last two hours or the last day, so a line that only
  climbs can be seen long before it matters.

A restart for the second reason happens at most once an hour for one account, and for the
third only when TPM has run for an hour. If neither cures anything (or a limit is set lower
than what a healthy TPM needs), the bot is therefore never restarted more often than it used
to be for no reason at all.

An installation that was set to one hour, which is what every installation was unless somebody
changed it, is moved to six hours once when this version first starts; the log says so. To
have the hour back: `nijasc-tpm config set restart_every 1h`, or *Settings > General*. It
stays that way.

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
| 📦 TPM is too old for Hypixel | Hypixel requires a newer Minecraft version than TPM speaks (mentions you) |
| 🔐 Microsoft sign-in needed → 🔓 Signed in | Link and code (mentions you) |
| ⌛ Login is taking too long · 🧊 TPM looked frozen | The watchdogs |
| ⬆️ TPM updated · 📡 Download failed | Updates |
| ⏸️ Paused · 🛑 Stopped · 🌐 Dashboard | Things you did, and the dashboard's address |
| 💰 Liquidation finished | Everything is sold, or the amount you named is reached. See [liquidate](#liquidate) |

Planned-restart messages can be switched off (`notify_scheduled_restarts`); problems are always
reported. Mentions need your `discordID` and can be switched off (`ping_on_alert`).

## Settings

`nijasc-tpm config` shows them with explanations; change one with
`nijasc-tpm config set KEY VALUE` and apply with `nijasc-tpm restart`.
Times are written like `30s`, `5m`, `1h`, `1h30m`, or `off`.

| Setting | Default | Meaning |
| --- | --- | --- |
| `restart_every` | `6h` | Planned restart of TPM. `off` disables it. See [planned restarts](#planned-restarts) |
| `auto_update` | `true` | Download new TPM releases before each start |
| `check_for_updates` | `true` | Look for new versions of nijasc-tpm itself and offer them on the dashboard |
| `network_checks` | `true` | Measure the connection to Hypixel and Coflnet for the Network tab |
| `upkeep` | `true` | After every start and every quarter of an hour: collect sold auctions, claim bids, list expired auctions and what the bot bought again. See [upkeep](#upkeep) |
| `screenshot_every` | `15m` | Keep a picture of what the bot sees this often. `off`: only when you press the button |
| `public_report` | `false` | Serve [the public report](#the-public-report) at `/public`, without login |
| `notifications` | `true` | Send Discord alerts |
| `webhook_url` | empty | Webhook for alerts. Empty = the one from TPM's `config.json5` |
| `webhook_username` | `nijasc-tpm` | Name shown on the alerts |
| `webhook_avatar_url` | empty | Picture shown on the alerts |
| `ping_on_alert` | `true` | Mention you when something needs you |
| `notify_scheduled_restarts` | `true` | Post a message for every planned restart |
| `startup_timeout` | `5m` | Restart if TPM has not logged in after this long |
| `stall_timeout` | `20m` | Restart if TPM prints nothing for this long while online |
| `idle_timeout` | `15m` | Restart if TPM is online but cannot flip for this long (not on its island, or not connected to Coflnet). At most once an hour. See [planned restarts](#planned-restarts) |
| `memory_limit` | `1500` | Restart TPM when it holds more memory than this, in MB, or more than half of the machine's memory, whichever is less. Looked at once TPM has run for an hour. `0` = no limit |
| `kick_restart_delay` | `1m` | Wait before reconnecting after a kick |
| `other_location_delay` | `10m` | Stay offline when you log in elsewhere |
| `max_backoff` | `5m` | Longest wait between retries when TPM keeps failing |
| `stop_timeout` | `10s` | How long TPM gets to exit before it is killed |
| `tpm_log_retention_days` | `7` | TPM writes a new log file on every start; older ones are deleted. `0` keeps all |
| `command` | empty | Advanced: run this shell command instead of the managed TPM program |
| `web_enabled`, `web_port`, `web_bind` | `false`, `8717`, `127.0.0.1` | The dashboard |
| `tunnel`, `tunnel_hostname` | `off`, empty | Cloudflare Tunnel: `off`, `quick`, `domain` or `token` |
| `node_url` | empty | On a main: the address nodes reach it at. Empty = the dashboard's own domain. `http://` only to a private network. See [several servers](#several-servers) |

`command`, `node_url` and the dashboard's own switch, port and address can only be changed on the
command line, never from the browser. The tunnel has its own form in the dashboard (Settings). TPM's own
settings (delays, relisting, skip, …) live in `config.json5`: edit them in the dashboard or with
`nijasc-tpm config tpm`.

## Updating nijasc-tpm

nijasc-tpm follows [semantic versioning](https://semver.org): `2.1.3` to `2.1.4` fixes things,
`2.2.0` adds things, `3.0.0` changes something you have to know about. Every version is a
[GitHub release](https://github.com/nijasc/TPM-Scheduler/releases) with its changelog.

- **On the dashboard**: when a newer release exists, a banner appears. nijasc-tpm looks every
  half hour, and at once when the TPM it just downloaded is newer than itself (the two are
  released together); *Look for updates now* on the Settings tab looks right away. *What's new*
  shows the changelog of everything since your version; *Update now* installs it. The scheduler and TPM
  restart (about a minute offline), the page reconnects by itself and you stay signed in.
- **Everything at once**, also as a repair when something is off:

  ```bash
  curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/update.sh | sudo bash
  ```

  (without `sudo` for an install in your home folder). It installs the newest nijasc-tpm over
  the one that is there, even if that already is the newest, downloads the newest TPM, brings
  the service files up to date and restarts once. The bot folder is not touched: `config.json5`,
  `nijasc-tpm.json`, the Microsoft login, the Coflnet session, statistics, logs, the dashboard
  password and the tunnel all stay as they are. `| sudo bash -s -- --no-tpm` leaves TPM alone.
- **On the server**: `nijasc-tpm self-update` (with `sudo` for a system-wide install).
  `nijasc-tpm self-update --check` only looks. `--ref main` installs the development version.
- `nijasc-tpm status` mentions a waiting update. Switch the check off with
  `nijasc-tpm config set check_for_updates false`.

What an update does: download the release archive, compare it with the SHA-256 GitHub reports,
unpack it next to the running version, make sure the new version starts, swap the two, bring the
systemd service files up to date and restart the scheduler. If any step fails, the old version
keeps running and the dashboard says why.

On a system-wide install the dashboard runs as the unprivileged bot user and cannot replace the
program in `/opt`. *Update now* therefore only leaves a request file in the bot folder; a small
root-owned systemd unit (`nijasc-tpm-update.path`, installed by the setup) notices it and runs
`nijasc-tpm self-update`. The request says nothing about *what* to install: root always fetches
the newest official release itself. Coming from 2.0.0, update once on the command line
(`sudo nijasc-tpm self-update`); that installs the helper.

## Files and folders

Everything that belongs to the bot is in one folder (`/var/lib/nijasc-tpm`, or `~/nijasc-tpm`
for a user install). Back up this folder and you have everything.

```
config.json5          TPM's settings (account, Discord, flipping)
nijasc-tpm.json       nijasc-tpm's settings
TPM-<version>-linux   the TPM program
logs/  SavedData/     written by TPM (SavedData/panel-<account>.json is what the Items tab shows,
                      hold-<account>.json whether the bot is on hold, stock-<account>.json what
                      it bought and has not listed yet)
.minecraft/           the saved Microsoft login (TPM runs with this folder as its home)
.cloudflared/         tunnel credentials, when you use your own domain
.nijasc-tpm/          control socket, logs, statistics, the leaderboard, flipping time, screenshots (screens/),
                      the liquidation that is running (liquidation.json), dashboard password
                      hash, cloudflared; on a main its nodes (nodes.json: names and hashes of
                      their secrets), on a node its main (node.json: its address and its secret)
accounts/<name>/      every further account: a folder like this one for it alone (config.json5,
                      logs/, SavedData/, .minecraft/, .nijasc-tpm/ with its console log and
                      statistics, and a link to the TPM program)
```

The first account lives in the bot folder itself, where it always did.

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
- The official TPM loader is not needed: nijasc-tpm downloads TPM itself and, unlike the loader,
  keeps going when GitHub cannot be reached.

## Security

- **TPM does not run as root.** A root install creates the user `nijasc-tpm`; the systemd unit
  adds `NoNewPrivileges`, a read-only system (`ProtectSystem=strict`, writable only in the bot
  folder), no access to `/home` and `/root`, and no capabilities. Root commands that touch the
  bot folder drop to that user first.
- **Downloads are verified**: HTTPS only, the release's SHA-256 from GitHub is checked (a file
  GitHub publishes no checksum for is not downloaded at all), version names and addresses are
  validated before anything is written, and a failed update never replaces a working copy.
  This holds for TPM, `cloudflared` and nijasc-tpm's own updates. It
  protects against damaged or tampered transfers. What TPM does is in [`tpm/`](tpm/) for you to
  read; it was written by a third party and is run as an unprivileged user for that reason.
- **TPM talks to nobody you did not choose.** The original TPM connected, unencrypted, to its
  author's server on every start; that server could control the bot and was sent your webhook.
  In the TPM built here that connection only exists if you set `backend` in `config.json5`,
  and that can only be done in the file on the server, not from the dashboard. Left are
  Hypixel, Microsoft (sign-in), Coflnet, Mojang's and Hypixel's public APIs and your Discord
  webhooks. The Coflnet session is sent to addresses of coflnet.com and to nothing else, also
  when Coflnet moves the connection to another of its servers.
- **Updates cannot be steered from the bot's side.** The dashboard (and so TPM, which runs as
  the same user) can only *ask* for an update of nijasc-tpm. On a system-wide install root does
  the work, reads nothing from the bot folder that decides what is installed, and touches the
  two status files there only while acting as the bot's user.
- **Secrets stay on the server.** Config, settings and logs are readable by the bot's user only.
  Webhook addresses, the Coflnet session and login tokens are masked in `status`, `config`, the
  dashboard and Discord messages, and taken out of console lines before they are shown or
  logged, whoever printed them.
- **What other players write cannot steer anything.** The scheduler reads TPM's console and
  acts on TPM's and Coflnet's own lines (a sign-in link, a kick, a required version). Chat is
  on that console too. Every such line is only recognised at the start of a line, where chat
  has its sender; a chat message cannot bring a line break or a carriage return of its own.
- **The public report** is the one page without a password, and it is off until you switch it
  on. It is not the dashboard with things hidden: it is built from a short list of rounded
  numbers, and names, items and single flips are never sent to it. See
  [the public report](#the-public-report).
- **Passkeys**, if you add any, sign in like the password does. The server keeps only public
  keys. A passkey is bound to the address it was made at, has to be confirmed with a
  fingerprint, face or PIN, answers a challenge that is good once and for three minutes, and
  can only be added by somebody who is signed in and types the password again. See
  [passkeys](#passkeys).
- **The dashboard** has one password (stored as a PBKDF2 hash), an HttpOnly/SameSite cookie,
  refuses cross-site requests, locks the login after repeated wrong passwords, sends a strict
  Content-Security-Policy, and never lets the browser change the start command, its password,
  the port and address it listens on, or TPM's `backend`. The tunnel can be changed in the
  browser, through a form that accepts only the four modes, a validated hostname and a token
  (which is never sent back). Sessions survive a restart as hashes of their random tokens, and
  end everywhere when the password is changed: an open page stops receiving within seconds.
  Through the tunnel it is HTTPS only: plain `http://` is sent on, and browsers are told to
  stay with HTTPS. Anyone who knows the password can type into TPM's console and move the
  tunnel, so choose a good one (the generated one is). For another lock in front of it, put
  [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/) on the hostname.
- **If the sign-in is locked and it was not you.** Eight wrong passwords from one address (one
  /64 for IPv6), or forty from everybody, lock the sign-in for ten minutes; browsers that are
  signed in keep working. Somebody can do that to you on purpose. `nijasc-tpm web password` on
  the server ends the lock at once, with a new password or the old one typed again.
- **Without the tunnel.** The dashboard listens on the server itself. If you make it listen
  on a public address instead, the password and everything else travel unencrypted: put a
  proxy with TLS in front. Behind a proxy of your own every visitor counts as the same one
  for the sign-in lock (only Cloudflare's word on who a visitor is gets believed, and only
  while a tunnel is on).
- **Releases** are built by jobs that cannot write to the repository or to a release, because
  building runs the install scripts of TPM's dependencies. The jobs that publish run none of
  that code. See the top of [`release.yml`](.github/workflows/release.yml).
- **Several servers.** A node calls its main and never the other way round, so a node opens no
  port. Join codes are good once and for an hour; the main keeps them, and the secret every node
  gets for itself, only as hashes, compared in constant time. Wrong codes and secrets lock that
  address out for ten minutes, without touching the dashboard's own sign-in lock. Secrets travel
  only over HTTPS, or plain HTTP to an address of a private network, and a node follows no
  redirect. The endpoints for nodes answer no browser (a request that says where it comes from,
  or carries a cookie, is refused), and a node's secret opens nothing of the dashboard. What a
  node reports is rebuilt on the main into short texts and numbers (links only to Microsoft's
  sign-in and to Coflnet), so a node that was taken over can show wrong figures and nothing else.
  The main can ask a node for a short list of things (pause, resume, restart, a TPM update, a
  console line, an account added or removed, the newest official nijasc-tpm) and nothing that
  runs a program of anybody's choosing or moves a secret; the node checks each again. Whoever
  has the main's dashboard password can steer every node, as they can every account.
- **Discord messages** cannot be abused to ping people or plant links: game text is only shown
  inside code blocks and mentions are restricted to your own ID.
- **The installer** downloads from this repository over HTTPS, checks a release against its
  SHA-256 and unpacks only regular files of the program. When GitHub cannot be asked which
  release is the newest, it stops instead of installing something else. It installs a program
  lying next to itself only from a folder that is yours and that not everybody may write to: a
  script saved to `/tmp` does not pick up what somebody else put there. As with any
  `curl | bash`, you are trusting this repository; clone and read it first if you prefer.

## Troubleshooting

`nijasc-tpm doctor` checks the usual suspects. Otherwise:

| Problem | Try |
| --- | --- |
| Nothing happens after setup | `nijasc-tpm status`, then `nijasc-tpm logs --scheduler` |
| "needs attention" | `status` says why. Fix it, then `nijasc-tpm resume` |
| TPM asks to sign in again and again | Sign in with the Microsoft account that **owns** the Minecraft account named in `igns` |
| Login keeps timing out | Hypixel down, or the account is banned. Look at `nijasc-tpm console` |
| "TPM is too old for Hypixel" | Hypixel raised the Minecraft version SkyBlock needs and TPM cannot connect with it. Only a newer TPM helps; nijasc-tpm installs it by itself when one is released. `nijasc-tpm update` looks right now |
| The dashboard looks like an older version after an update | A cache between the server and your browser kept the old script (Cloudflare keeps scripts for four hours). From the version after 2.10.0 on this cannot happen: the script's address changes with its content, and a page that still runs an old one reloads itself. Coming from 2.10.0 or older, reload once without the cache (Ctrl+Shift+R; on a phone, clear the site's data) |
| Coflnet says "not linked" | Press **Sign in to Coflnet** on the dashboard (or follow Coflnet's link in the console) once; the bot notices by itself and the session is then remembered |
| The worth dipped to nothing after restarts | That was a bug up to 2.13: samples were written before purse and auction house were read. Such samples are taken out when you update. To start the line over: *Settings > Danger zone > Worth and flipping time* |
| No "Update now" button, only a command | The update helper is missing (installs made with 2.0.0). Run `sudo nijasc-tpm self-update` once |
| An update "did not finish" | `journalctl -u nijasc-tpm-update -n 50` (user install: `nijasc-tpm logs --scheduler` and `~/nijasc-tpm/.nijasc-tpm/update.log`) |
| Service will not start | `journalctl -u nijasc-tpm -n 50` (user install: `journalctl --user -u nijasc-tpm -n 50`) |
| User install stops when you log out | `sudo loginctl enable-linger $USER` |
| `sudo nijasc-tpm: command not found` | Use `sudo /usr/local/bin/nijasc-tpm …` (some systems leave `/usr/local/bin` out of sudo's path) |
| Forgot the dashboard password | `nijasc-tpm web password` |
| Dashboard login is locked | Wait ten minutes, or restart the scheduler: `nijasc-tpm restart --service` |

## Development

```bash
git clone https://github.com/nijasc/TPM-Scheduler.git && cd TPM-Scheduler
git config core.hooksPath .githooks     # checks commit messages (see below)
./nijasc-tpm --home /tmp/bot setup      # run straight from the checkout
python3 -m unittest discover -s tests   # the test-suite (standard library only)
```

The tests run the real supervisor, CLI, guided setup, installer and self-update against stand-ins
for TPM, Discord, GitHub, `cloudflared` and `systemctl` (`tests/fake_*.py`, `tests/support.py`);
they need no network and no root. The dashboard's script is plain JavaScript with no build step.
`tests/jscheck.py` checks its structure, and CI runs it for real: in jsdom, a stand-in for a
browser, against answers recorded from the real API (`tests/web/`; `cd tests/web && npm install
&& npm test` where there is Node).

CI also opens every page in Chromium, at the size of a desktop and of a phone, and measures it
(`tests/browser/`): nothing out of the screen, no text cut off or squeezed to a word a line, no
control on top of text, no chart label outside its chart. It does so for pages as they are
opened and for pages after something was pressed or went wrong (a question that asks for the
password, an amount typed in, a page that could not be loaded). What it finds fails the build.
The pictures it takes are an artefact of the run and, so that they can be looked at
without signing in, the content of the branch
[`dashboard-pages`](../../tree/dashboard-pages): one commit, replaced on every push to `main`,
drawn from the made-up data in `tests/web/fixtures.json`. That branch is not part of the
program and can be deleted at any time; the next push makes it again. The pictures are as tall
as their pages; `tools/cut_png.py` cuts one into parts that can be read.

### Commits and releases

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org), because
[release-please](https://github.com/googleapis/release-please) reads them to choose the next
version and to write `CHANGELOG.md`:

| Message | Effect on the next release |
| --- | --- |
| `fix: …` | patch (2.1.0 → 2.1.1) |
| `feat: …` | minor (2.1.0 → 2.2.0) |
| `feat!: …`, `fix!: …` or a `BREAKING CHANGE:` footer | major (2.1.0 → 3.0.0) |
| `docs:`, `test:`, `ci:`, `build:`, `chore:`, `refactor:`, `style:`, `perf:`, `revert:` | none by themselves |

A scope is optional: `feat(dashboard): …`. `tools/check_commit.py` enforces the format, locally
through the `commit-msg` hook and in CI.

Releasing: every push to `main` makes release-please open or update a pull request named
*chore(main): release X.Y.Z* with the version bump (`version.txt`, `nijasc_tpm/__init__.py`,
`.release-please-manifest.json`) and the changelog. Merging it tags `vX.Y.Z`, publishes the GitHub
release and attaches `nijasc-tpm.tar.gz`, which is what installs and self-updates download, and
`TPM-rewrite-linux`, the TPM built from `tpm/`, which running schedulers fetch by themselves. Do
not edit the version by hand. For the pull requests to be created, enable *Allow GitHub Actions to
create and approve pull requests* under the repository's Settings > Actions > General.

```
install.sh              one-command installer
nijasc-tpm              entry point
nijasc_tpm/supervisor   the long-running process: what all accounts share
nijasc_tpm/instance     one account: runs its TPM on a pseudo-terminal, decides when to restart
nijasc_tpm/detectors    what TPM's output means
nijasc_tpm/messages     the Discord messages      notifier, webhook: delivery
nijasc_tpm/updater      download and verify TPM   tunnel: cloudflared
nijasc_tpm/selfupdate   nijasc-tpm's own updates  service: systemd, the update helper
nijasc_tpm/wizard       guided setup (terminal)   web/: the page, with the browser wizard
nijasc_tpm/accounts     the folders of further accounts
nijasc_tpm/webapp       dashboard API             httpd: its small HTTP server
nijasc_tpm/cli          the command               control: socket between CLI and supervisor
tools/check_commit.py   commit message check      .github/: tests, TPM build, releases
tpm/                    TPM itself (Node.js, AGPL-3.0); see tpm/README.md
```

TPM is JavaScript and needs Node.js 22 to run or build (`cd tpm && npm ci && node index.js`); the
scheduler and its tests do not. CI builds TPM for every push and pull request and keeps the
program as a downloadable artifact, so a change to `tpm/` can be tried before it is released.
Commits that touch it use the scope `tpm`, for example `fix(tpm): …`.

## Credits and licence

nijasc-tpm started as a fork of [CoreClient TPM-Scheduler](https://github.com/CoreClientIO/TPM-Scheduler)
by NonNull and was rewritten from there. TPM was made by [IcyHenryT](https://github.com/IcyHenryT/TPM-rewrite);
the copy in [`tpm/`](tpm/) continues it (see [tpm/README.md](tpm/README.md) for what changed).
This project is not affiliated with the original TPM, Coflnet, Cloudflare or Hypixel.

Two licences apply:

- **`tpm/`** (TPM): GNU Affero General Public License v3, see [tpm/LICENSE](tpm/LICENSE). The
  `TPM-rewrite-linux` program attached to releases is built from exactly that folder.
- **Everything else** (nijasc-tpm): MIT, see [LICENSE](LICENSE). It runs TPM as a separate program.
