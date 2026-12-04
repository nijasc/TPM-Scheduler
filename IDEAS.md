# Ideas

Things nijasc-tpm and TPM could do next. Nothing here is built yet. Each idea says what it
would do, why it is worth having, and how much work and risk it is, so that it is easy to pick.

The aim they are measured against: **a dashboard that is friendly to use and can do a lot, while
showing little at once.** A new feature gets a button where the thing it acts on already is, or a
page of its own. It does not get a card on the Overview.

Effort: **S** = an evening, **M** = a few days, **L** = a week or more.
Risk: how much can go wrong for the account or the coins if the feature has a bug.

## Picked first, if it were up to me

| # | Idea | Effort | Risk |
| --- | --- | --- | --- |
| 1 | [Run the dashboard in a real browser before every release](#1-run-the-dashboard-in-a-real-browser-before-every-release) | M | none |
| 2 | [Record the real menus, once](#2-record-the-real-menus-once) | S | none |
| 5 | [Collect everything with one button](#5-collect-everything-with-one-button) | S | low |
| 9 | [Say why no flips arrive](#9-say-why-no-flips-arrive) | S | none |
| 14 | [A second factor for the login](#14-a-second-factor-for-the-login) | M | none |

The first two are about trust in what is already there. The dashboard has grown a lot and not
one line of its script has ever been run before it reached you; and everything the bot clicks
through is still checked against menus written from memory. Numbers 5 and 9 are small and make
the dashboard answer the two questions it gets asked most. Number 14 matters because the
dashboard can now sell items and is reachable from the internet.

## Trust in what is there

### 1. Run the dashboard in a real browser before every release

The dashboard's script is checked for balanced brackets and for certain lines being present.
Nothing ever executes it before a release: a typo in a function that draws a card blanks the
page, and the first to see it is you.

Let CI start the scheduler with a stand-in for TPM, open the dashboard in a headless browser,
click through every page at a desktop and a phone size, and fail on any script error. Keep a
screenshot of each page as a build artefact: that also makes layout changes reviewable.

Effort M. No risk. CI has Node already (it builds TPM with it).

### 2. Record the real menus, once

`/nt record` exists, and `tpm/test/menus/` holds one example written by hand. The step that
makes it worth something is yours and takes ten minutes: switch recording on (`/nt record on`),
let the bot list, sell, collect and relist once, and copy the files from `SavedData/menus/` into
`tpm/test/menus/`. From then on every release is checked against what Hypixel really sends.

The menus that matter: Auction House, Manage Auctions, Create BIN Auction, BIN Auction View
(somebody else's, your own running one, your own expired one), Confirm Purchase, Auction View
with the bid button, the profile menu and the SkyBlock menu with the cookie.

Effort S. No risk: recording only reads. Read the files before committing them; other players'
names are in the lore.

### 3. Stop a broken build before it is merged

A release without the TPM program can no longer happen: the release workflow builds and checks
TPM first and releases nothing unless that worked, and nijasc-tpm skips a release without TPM.
What can still happen is that a broken commit lands on `main` and the release waits until the
next push fixes it.

Require the "Build TPM" check before a pull request can be merged (GitHub: Settings → Branches →
protect `main`). The release pull request then cannot be merged while the build is red. This is a
setting of the repository, not something a commit can do.

Effort S.

### 4. Try a new TPM before trusting it

After an update, watch the new TPM for a quarter of an hour. If it crashes repeatedly or never
reaches SkyBlock, go back to the version that ran before and say so on Discord. The scheduler
keeps the old program anyway.

Effort M.

## Items and selling

### 5. Collect everything with one button

Sold auctions wait to be collected until the bot gets to them, and after a restart there can be
several. A **Collect** button on the Items tab, next to Refresh, that claims every sold and
expired auction now ("Claim All" in the game's own menu). The total on the Overview then shows
coins instead of promises.

Effort S. Risk: low, it presses one button the game itself offers.

### 6. "Never sell this" from the inventory

`sellInventoryKeep` is a list in the TPM config. Make it a press: hold an item in the inventory
grid, choose "keep", and its tag goes onto the list; the item gets a small lock. And the reverse.

Effort S.

### 7. Show the price a cut would stop at

The Cut button says the next price. Next to the cost, show the floor as well: the price at which
the sale still covers the cost and every fee. An auction then says at a glance how much room it
has left, without pressing anything.

Effort S. The number is already worked out; it is not passed on.

### 8. Stacks

Stacks are never sold from the dashboard, because it is not certain whether Coflnet's price for
a stack is for one item or for all of them. Find that out (compare with the price per piece from
Coflnet's item endpoint) and list stacks at price per piece times the count.

Effort S once the answer is known. Risk: high if the answer is wrong by a factor of 64, which is
why it is not done yet.

## Coflnet

### 9. Say why no flips arrive

"Your settings blocked 135 in the last minute" is in the console every minute and nobody reads
it. Count those lines, and Coflnet's "skipped buying … because …" lines, and show them on the
Coflnet page as one row: offered, blocked by your settings, skipped for the purse, bought. A bot
that is online and buys nothing then explains itself.

Effort S.

### 10. Change Coflnet's settings from the dashboard

The flip settings are shown now. Minimum profit, maximum cost and the finders could be changed
there too (`/cofl set …`), and whole configs loaded by name. Presets follow from that: a careful
one for a small purse, another for the hours you are asleep.

Effort M. Risk: low. Coflnet applies the same limits to whatever is sent.

### 11. Switch a losing finder off where you see it

The Profit card lists what each finder earned. Next to a finder that lost coins over the last 30
days, a button that switches it off on Coflnet, and one to switch it back on. Depends on idea 10.

Effort S after 10.

## Money

### 12. A spending limit

Stop buying when the purse falls below a floor, when a day's spending passes a limit, or when one
flip would cost more than a share of the purse. Coflnet has part of this; a limit on the bot's
side also holds when Coflnet's settings are wrong or were reset, which happened in the log from
4 December ("You are not logged in, setting will reset").

Effort S in TPM, plus three fields under TPM config. Risk: low, it only ever buys less.

### 13. Bank: keep the purse at a set level

TPM already knows how to move coins to and from the bank. Use it: deposit what is above a ceiling
(so that one mistake cannot cost everything), withdraw when the purse is below what the next
flips need. The total on the dashboard would then be purse + bank + auctions.

Effort M. Risk: medium, it moves coins by itself. Needs the same "read the amount back from the
menu before confirming" guard the verification bid has.

## Access

### 14. A second factor for the login

The dashboard can sell the inventory and cut prices, and it is reachable from the internet
through the tunnel. One password protects it. Add a six-digit code from an authenticator app
(TOTP): a QR code to scan under Settings, recovery codes, and the code is asked for after the
password. It needs nothing but the standard library.

Effort M. No risk to the bot; the risk is locking yourself out, which the command line can undo.

### 15. Who is signed in

A list of the browsers that are signed in (when, from where, which device) with "sign out" next
to each and "sign out everywhere". Today a session ends when it expires or when you press the
button in that same browser.

Effort S.

### 16. A link that only shows

A second, read-only address or password: everything is visible, nothing can be pressed. For a
second screen, or for showing a friend the profit without handing over the bot.

Effort S.

## Telling you things

### 17. A daily summary on Discord

At a set time: bought, sold, real profit, total worth, the best and the worst flip, anything that
needed attention. One message instead of a stream. Everything it needs is counted already.

Effort S.

### 18. Booster cookie watch

TPM reads how long the cookie lasts on every start and buys one when it runs low. Put the time
left into the "today" line when it is under two days, and warn on Discord a day before it ends:
without a cookie the bot cannot use the auction house from its island.

Effort S.

### 19. What the bot did, in words

The console is the bot's raw output. A second view of the same thing for people: one line per
event, newest first ("bought Hyperion for 45M", "listed it for 60M", "cut Terminator to 1.9M",
"collected 3 sales", "restarted: planned"). It would live on the Console page behind a switch,
not on the Overview.

Effort M.

### 20. An address for outside monitoring

A plain `/healthz` without login that says "running" or "needs attention" and nothing else, so
that a service such as Uptime Kuma or healthchecks.io can call when the machine itself is gone,
which is the one case the bot cannot report by itself.

Effort S. It must give away nothing but the one word.

## Bigger

### 21. Several accounts, each on its own

Pause, resume and restart one account without touching the others, and statistics, worth and
profit per account. TPM can start and stop single bots; the scheduler treats TPM as one thing
today.

Effort L.

### 22. A copy of what cannot be rebuilt

The bot folder holds the config, the saved Microsoft login, the statistics, the worth history and
the ledger of what each item cost. Write a dated archive of it once a day (without the TPM
program and the logs), keep the last seven, and offer the newest as a download under Settings.

Effort S. The archive contains the login, so it must be written with the same rights as the
folder and never leave the machine by itself.

---

## Built from the last list

For the record, what was on this list before and exists now:

- **Real profit per flip**: what each sale earned after fees and cost, per day and per finder.
- **Worth over time**: purse plus auctions as a line over 2, 30 or 90 days.
- **Price cuts** for auctions that do not sell, by hand or on a schedule, with a floor.
- **Menu recorder** (`/nt record`), and checks that run against the recordings.
- Also: one command and one button that update everything, a five-place dashboard with a lean
  Overview, the phone layout and the installable app.
