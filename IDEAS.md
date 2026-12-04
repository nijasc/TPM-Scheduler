# Ideas

Things nijasc-tpm and TPM could do next. Nothing here is built yet. Each idea says what it
would do, why it is worth having, and how much work and risk it is, so that it is easy to pick.

Effort: **S** = an evening, **M** = a few days, **L** = a week or more.
Risk: how much can go wrong for the account or the coins if the feature has a bug.

## Picked first, if it were up to me

| # | Idea | Effort | Risk |
| --- | --- | --- | --- |
| 1 | [Real profit per flip](#1-real-profit-per-flip) | M | none |
| 2 | [Worth over time](#2-worth-over-time) | S | none |
| 7 | [Price cuts for auctions that do not sell](#7-price-cuts-for-auctions-that-do-not-sell) | M | medium |
| 12 | [Record Hypixel's menus for the tests](#12-record-hypixels-menus-for-the-tests) | M | none |
| 13 | [Never release without a TPM program](#13-never-release-without-a-tpm-program) | S | none |

The first two cost nothing to run and answer the question the whole bot exists for: does it earn.
Number 12 removes the biggest weakness of the project as it stands: nothing that touches
Hypixel's menus can be tested before it runs on the real server.

## Money

### 1. Real profit per flip

Today the dashboard shows what was bought and sold, and the profit Coflnet *expected* at the
moment of buying. It does not show what a flip actually earned.

Join each purchase to its sale (TPM knows the item's id for both), subtract Hypixel's listing fee
and the tax on collecting, and show: profit per flip, per day and per hour, how long items take
to sell, and which of Coflnet's finders earn and which lose. The per-finder table is the part
that changes decisions: it says which finder to switch off.

Effort M. Needs the item's id on the purchase and the sale line TPM prints, and a small history
file next to the statistics.

### 2. Worth over time

The total worth (purse + auctions + inventory) is now known every quarter of a minute. Keep one
sample an hour and draw it as a line on the Overview, per account and summed. A bot that buys
a lot and sells little shows up here long before the purse runs dry.

Effort S. The data and the chart component both exist.

### 3. A spending limit

Stop buying when the purse falls below a floor, when a day's spending passes a limit, or when one
flip would cost more than a share of the purse. Coflnet has part of this (`maxCost`, "max 2/3 of
the purse"); a limit on the bot's side also holds when Coflnet's settings are wrong or reset,
which happened in the log from 4 December ("You are not logged in, setting will reset").

Effort S in TPM, plus three fields on the dashboard. Risk: low, it only ever buys less.

### 4. Bank: keep the purse at a set level

TPM already knows how to move coins to and from the bank. Use it: deposit what is above a ceiling
(so a kick or a scam trade cannot cost everything), withdraw when the purse is below what the
next flips need.

Effort M. Risk: medium, it moves coins by itself. Would need the same "check the amount in the
menu before confirming" guard the verification bid has.

### 5. Booster cookie watch

TPM reads how long the cookie lasts on every start and buys one when it runs low. Show the time
left on the dashboard and warn on Discord a day before it ends: without a cookie the bot cannot
use the auction house from its island.

Effort S.

## Selling

### 6. Keep list from the Items tab

`sellInventoryKeep` is a setting in the TPM config. Make it a click: point at an item in the
inventory, choose "never sell this", and its tag goes onto the list. And the reverse.

Effort S.

### 7. Price cuts for auctions that do not sell

An auction that expired is listed again at 97% of its price; one that sits unsold for two days
stays as it is. Add a schedule: after N hours without a buyer, take the auction back and list it
again some percent cheaper, never below what was paid plus fees unless that is allowed
explicitly. Show on the Items tab what each auction cost, so that the floor is visible.

Effort M. Risk: medium. Every cut is a decision to earn less; the floor is what keeps a bug from
selling at a loss.

### 8. A dry run for "sell"

`/nt sell` lists at once. A `/nt price` that only looks the prices up and writes them down
would let the dashboard show, before the question "sell?", exactly what each item would be listed
for and what Hypixel's fee would be, instead of a price that may be half an hour old.

Effort S.

### 9. Stacks

Stacks are never sold from the dashboard, because it is not certain whether Coflnet's price for a
stack is for one item or for all of them. Find that out (compare with the item's price per piece
from Coflnet's item endpoint) and list stacks at price per piece times the count.

Effort S once the answer is known. Risk: high if the answer is wrong by a factor of 64, which is
why it is not done yet.

## Coflnet

### 10. Change Coflnet's settings from the dashboard

The flip settings are shown now. Minimum profit, maximum cost and the finders could be changed
there too (`/cofl set …`), and whole configs loaded by name. Presets would follow from that: a
careful one for a small purse, another for the hours the user is asleep.

Effort M. Risk: low. Coflnet applies the same limits to whatever is sent.

### 11. Say why no flips arrive

"Your settings blocked 135 in the last minute" is in the console every minute and nobody reads
it. Count those lines, and Coflnet's "skipped buying … because …" lines, and show them: flips
offered, blocked by settings, skipped for the purse, bought. A bot that is online and buys nothing
then explains itself.

Effort S.

## Testing and releases

### 12. Record Hypixel's menus for the tests

The checks in `tpm/test` play Hypixel's menus from memory: what a menu is called, which slot
holds the button. If the memory is wrong, the check passes and the bot fails on the server.

Add `/nt record`: it writes the menu that is open (title, every slot's item, name and lore) to
a file. Do that once for each menu the bot uses (auction house, manage auctions, create auction,
auction view, confirm, the profile and cookie menus) and use the files as the fixtures of the
tests. From then on the tests check against what Hypixel really sends, and a change on Hypixel's
side is one new recording away from a failing test instead of a broken bot.

Effort M. No risk: recording only reads.

### 13. Never release without a TPM program

Releases 2.2.0 and 2.3.0 were published without the TPM program because its build failed after
the release had been created. nijasc-tpm copes with that now: it takes the newest release that
carries TPM and skips the ones that do not. What is left is to stop such a release from being
made:

- GitHub: require the "Build TPM" check before a pull request can be merged (Settings → Branches
  → protect `main`). The release pull request then cannot be merged while the build is broken.
  This is a setting of the repository, not something a commit can do.
- The release workflow: build TPM first and create the release only if that worked, instead of
  attaching the program to a release that already exists.

Effort S.

### 14. Try a new TPM before trusting it

After an update, watch the new TPM for a quarter of an hour. If it crashes repeatedly or never
reaches SkyBlock, go back to the version that ran before and say so on Discord. The scheduler
keeps the old program anyway.

Effort M.

## Dashboard

### 15. A page per flip

A searchable list of every flip with picture, buy and sell price, profit, finder and how long it
took, and a CSV download. Follows from idea 1.

Effort M.

### 16. Several accounts, each on its own

Pause, resume and restart one account without touching the others, and statistics per account.
TPM can start and stop single bots; the scheduler treats TPM as one thing today.

Effort L.

### 17. A daily summary on Discord

At a set time: bought, sold, profit, worth, the best and the worst flip, anything that needed
attention. One message instead of a stream.

Effort S, once idea 1 exists for the profit.

### 18. An address for outside monitoring

A plain `/healthz` without login that says "running" or "needs attention" and nothing else, so
that a service such as Uptime Kuma or healthchecks.io can call when the machine itself is gone,
which is the one case the bot cannot report by itself.

Effort S. It must give away nothing but the one word.

## Safety of the coins

### 19. Ask twice for expensive items

Selling from the dashboard asks once, whatever the item is worth. Above an amount you set, ask for
the item's name to be typed, the way GitHub asks before a repository is deleted. A password that
leaked or a click on the wrong row then costs nothing.

Effort S.

### 20. A copy of what cannot be rebuilt

The bot folder holds the config, the saved Microsoft login, the statistics and the flip history.
Write a dated archive of it once a day (without the TPM program and the logs), keep the last
seven, and offer the newest as a download on the Settings tab.

Effort S. The archive contains the login, so it must be written with the same rights as the
folder and never leave the machine by itself.
