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
| 10 | [Tell flips from coins you moved yourself](#10-tell-flips-from-coins-you-moved-yourself) | M | none |
| 34 | [Restart less often](#34-restart-less-often) | S | low |
| 31 | [The packager and three unused packages](#31-the-packager-and-three-unused-packages) | S | low |
| 13 | [A second factor for the login](#13-a-second-factor-for-the-login) | M | none |

The first makes the two numbers you look at most, profit and profit per hour, mean flips and
nothing else. The second is the cheapest two percent of flipping time there is to be had. The
third closes the one part of a release that no lock file names. The last matters because the
dashboard can sell items and move Coflnet plans, and is reachable from the internet: a passkey
signs in now, but the password alone still does too.

## Trust in what is there

### 1. Stop a broken build before it is merged

A release without the TPM program can no longer happen: the release workflow builds and checks
TPM first and releases nothing unless that worked, and nijasc-tpm skips a release without TPM.
What can still happen is that a broken commit lands on `main` and the release waits until the
next push fixes it.

Require the "Build TPM" check before a pull request can be merged (GitHub: Settings → Branches →
protect `main`). The release pull request then cannot be merged while the build is red. This is a
setting of the repository, not something a commit can do.

Effort S.

### 2. Try a new TPM before trusting it

After an update, watch the new TPM for a quarter of an hour. If it crashes repeatedly or never
reaches SkyBlock, go back to the version that ran before and say so on Discord. The scheduler
keeps the old program anyway.

Effort M.

## Items and selling

### 3. "Never sell this" from the inventory

`sellInventoryKeep` is a list in the TPM config. Make it a press: hold an item in the inventory
grid, choose "keep", and its tag goes onto the list; the item gets a small lock. And the reverse.

Effort S.

### 4. Show the price a cut would stop at

The Cut button says the next price. Next to the cost, show the floor as well: the price at which
the sale still covers the cost and every fee. An auction then says at a glance how much room it
has left, without pressing anything.

Effort S. The number is already worked out; it is not passed on.

### 5. Stacks

Stacks are never sold from the dashboard, because it is not certain whether Coflnet's price for
a stack is for one item or for all of them. Find that out (compare with the price per piece from
Coflnet's item endpoint) and list stacks at price per piece times the count.

Effort S once the answer is known. Risk: high if the answer is wrong by a factor of 64, which is
why it is not done yet.

## Coflnet

### 6. Change Coflnet's settings from the dashboard

The flip settings are shown now. Minimum profit, maximum cost and the finders could be changed
there too (`/cofl set …`), and whole configs loaded by name. Presets follow from that: a careful
one for a small purse, another for the hours you are asleep.

Effort M. Risk: low. Coflnet applies the same limits to whatever is sent.

### 7. Switch a losing finder off where you see it

The Profit card lists what each finder earned. Next to a finder that lost coins over the last 30
days, a button that switches it off on Coflnet, and one to switch it back on. Depends on idea 6.

Effort S after 6.

### 8. Warn before a plan or a slot ends

The Coflnet page can read when each plan, slot and license ends. Read it once a day by itself
and say so on Discord three days before one ends, with the account it is on: a bot that drops
to the free flip finder overnight earns a fraction and looks fine on the dashboard.

Effort S. No risk: it only asks Coflnet what the page already asks.

### 9. Sell out faster

Selling out lists at Coflnet's price and waits for buyers. Give the plan an urgency: "by
tomorrow" lowers every auction by a few percent every few hours, down to a floor you set (what
it cost, or a share of Coflnet's price). The price cuts that exist do the lowering; the plan
would only switch them on for as long as it runs.

Effort S. Risk: low, with the floor. It sells below the price by design, so the page has to
say what that costs before it starts.

## Money

### 10. Tell flips from coins you moved yourself

Profit is the worth at the end minus the worth at the start, so coins you put into the purse
or take out of it count as profit or loss. The bot knows what it bought and sold, and what
that cost. A change of the purse that no purchase, sale or fee explains was made by hand: mark
it on the line of the worth and leave it out of profit and profit per hour.

Effort M. No risk, it only reads. It needs care with the first minutes after a start, when
sales that happened while the bot was away are collected.

### 11. A spending limit

Stop buying when the purse falls below a floor, when a day's spending passes a limit, or when one
flip would cost more than a share of the purse. Coflnet has part of this; a limit on the bot's
side also holds when Coflnet's settings are wrong or were reset, which happened in the log from
4 December ("You are not logged in, setting will reset").

Effort S in TPM, plus three fields under TPM config. Risk: low, it only ever buys less.

### 12. Bank: keep the purse at a set level

TPM already knows how to move coins to and from the bank. Use it: deposit what is above a ceiling
(so that one mistake cannot cost everything), withdraw when the purse is below what the next
flips need. The total on the dashboard would then be purse + bank + auctions.

Effort M. Risk: medium, it moves coins by itself. Needs the same "read the amount back from the
menu before confirming" guard the verification bid has.

## Access

### 13. A second factor for the login

The dashboard can sell the inventory and cut prices, and it is reachable from the internet
through the tunnel. A passkey signs in without the password now, but the password alone still
does too. Two ways to close that: a six-digit code from an authenticator app (TOTP) that is
asked for after the password, or a switch "passkeys only" that takes the password out of the
sign-in form once a passkey exists (the command line stays the way back in). Both need nothing
but the standard library.

Effort M. No risk to the bot; the risk is locking yourself out, which the command line can undo.

### 14. Who is signed in

A list of the browsers that are signed in (when, from where, which device) with "sign out" next
to each and "sign out everywhere". Today a session ends when it expires or when you press the
button in that same browser.

Effort S.

### 15. A link that only shows

A second, read-only password: everything is visible, nothing can be pressed. For a second
screen on the wall, or for somebody who helps you with the settings. (Showing the profit around
is what the public report is for; this is the whole dashboard, names and all, without its
buttons.)

Effort S.

## Telling you things

### 16. A picture when something goes wrong

Screenshots are kept every quarter of an hour. The ones worth having are from the moment
before a kick, a purchase that failed, or a menu the bot did not expect. Keep one by itself at
those moments, mark it in the library, and link it from the Discord message about it.

Effort S. No risk: TPM writes its screen down anyway.

### 17. The report as a weekly post

The public report's numbers, once a week, as one Discord message to a webhook of its own:
profit, per hour, flipping time, flips. Like the page, without names and with rounded coins,
so that it can go into a channel other people read.

Effort S.

### 18. A daily summary on Discord

At a set time: bought, sold, real profit, total worth, the best and the worst flip, anything that
needed attention. One message instead of a stream. Everything it needs is counted already.

Effort S.

### 19. A word on Discord before the cookie ends

The dashboard says when a booster cookie ends within two days and asks for action when there
is none, and the bot gets the next one while the last still runs. What is missing is a message
on Discord a day before a cookie ends where the bot could not get one (too expensive, the purse
too small): the dashboard says it, but nobody may be looking.

Effort S.

### 20. What the bot did, in words

The console is the bot's raw output. A second view of the same thing for people: one line per
event, newest first ("bought Hyperion for 45M", "listed it for 60M", "cut Terminator to 1.9M",
"collected 3 sales", "restarted: planned"). It would live on the Console page behind a switch,
not on the Overview.

Effort M.

### 21. An address for outside monitoring

A plain `/healthz` without login that says "running" or "needs attention" and nothing else, so
that a service such as Uptime Kuma or healthchecks.io can call when the machine itself is gone,
which is the one case the bot cannot report by itself.

Effort S. It must give away nothing but the one word.

## Bigger

### 22. Measure the network once for all accounts

Every account checks the connection to Hypixel and to Coflnet by itself. With eight accounts
that is eight times the same answer from the same machine. Measure once and share it; what
differs per account (its own ping in the game, Coflnet's delay for it) stays its own.

Effort S.

### 23. Take a reset back

The danger zone deletes for good. Before it resets anything, keep what was there for a week
and offer "undo" on the same page.

Effort S.

### 24. Split an old config with several names into accounts

A config from before accounts existed may still hold several names in one TPM: they share one
process, one console and one set of statistics, and a crash takes all of them down. Offer one
button (and `nijasc-tpm account split`) that turns each name into an account of its own, with
its saved login and its part of the settings, and leaves the first where it is.

Effort S. Risk: low. Nothing is deleted before the new accounts have started once.

### 25. A copy of what cannot be rebuilt

The bot folder holds the config, the saved Microsoft login, the statistics, the worth history and
the ledger of what each item cost. Write a dated archive of it once a day (without the TPM
program and the logs), keep the last seven, and offer the newest as a download under Settings.

Effort S. The archive contains the login, so it must be written with the same rights as the
folder and never leave the machine by itself.

### 26. The Network charts show the period that is chosen

A line chart runs from its first measurement to its last. With "Last 2 hours" chosen and one
measurement taken, both ends of the axis read the same minute and the chart is a dot at its
left edge. Let the axis be the chosen period instead (two hours, a day): a new install shows
where its first values lie in it, and a gap in the measuring shows as a gap.

Effort S. No risk.

### 27. One way to write coins

"900.0M" stands next to "900K" and "1.20B": below 10M a number has two decimals, above it one,
whatever it needs. Three significant digits everywhere ("900M", "87.3M", "4.15M") would read
more evenly. It changes the largest numbers on the page ("166.6M" becomes "167M"), so it is a
matter of what you want to see; the exact figure stays in the tooltip either way.

Effort S. No risk.

### 28. Pin the build's actions to a commit, and let a bot move the pins

The workflows name actions by major version (`actions/checkout@v7`). Whoever controls such
a tag controls what runs, and the release job runs with the right to publish. Naming each
action by commit closes that; Dependabot (one small file) then proposes the updates, so the
pins do not go stale. Left out of the security review's fixes because it changes how the
workflows are kept up to date, which is yours to decide.

Effort S. No risk to accounts; a pin that is never updated is a maintenance cost.

### 29. Pictures through the server

Skins come from mc-heads.net and item pictures from Coflnet, fetched by the browser: both see
the address of whoever looks at the dashboard, together with account names and item tags.
The scheduler could fetch and keep them instead (a few kilobytes each) and serve them itself.
The public report already draws its own faces for that reason.

Effort M. No risk.

### 30. Only answer to names the dashboard is known by

The dashboard answers whatever `Host` a request names. A page on another site can abuse
that to reach the sign-in of a dashboard that only listens on the machine itself (DNS
rebinding). It gets no further than the sign-in and its lock, so this was left as it is:
refusing unknown names would lock out everybody who reaches the dashboard through a proxy
of their own. A list of allowed names in the settings, empty by default, would close it for
those who want it.

Effort S. Risk: a wrong entry locks the owner out until it is fixed on the server.

## From the reviews of December 2026

Found by the reviews (security, the numbers, what slows buying, the pages' flows) and not built
with the rest, each for a reason that is yours to weigh.

### 31. The packager and three unused packages

The program that turns `tpm/` into one file (`@yao-pkg/pkg`) is fetched by version with `npx`,
and its own dependencies are resolved anew at every build: it is the one part of a release
that no lock file names. And `tpm/package.json` lists `fs`, `path` and `readline`, which Node
has built in; the packages of those names are never loaded, only installed. Put the packager
into a lock file of its own and drop the three. Both change `package.json`, so the build makes
a new lock file once.

Effort S. Risk: a build that fails until the new lock file is in.

### 32. Only let Coflnet type what it needs to

Whatever Coflnet sends as "execute" is typed into the game as it is. That is how Coflnet
opens auctions and runs its own commands, and it is also everything a Coflnet server that was
taken over would need to make the bot run any command. On hold the bot buys nothing now,
however an auction is opened. The next step is a list of what may be typed (`/cofl ...`,
`/viewauction <id>`), with the rest written to the console instead.

Effort S. Risk: a command Coflnet relies on that is not on the list stops working; it would
show in the console.

### 33. Look at the bids only when there are some

The upkeep opens "View Bids" four times an hour. The auction house's first menu already says
whether there are bids at all, and the look at the auctions passes through it. Reading it there
would cut the looks that take the bot from five or six an hour to about two.

Effort S. Risk: low; the check of that button's words is one more thing written from memory
until the menus are recorded.

### 34. Restart less often

A planned restart costs about a minute of flipping each time (the way back to the island and
the start-up checks), which at one an hour is about 2% of the time: more than everything the
dashboard's own looks take together. The default could be every six hours, with the restart
kept for when something is wrong (a bot that says nothing, a memory that grows).

Effort S. Risk: whatever the hourly restart was hiding shows up.

### 35. What the bot was told not to list

TPM has a list of items and finders it never lists by itself (`doNotRelist`). The upkeep's
"sell what the bot bought" does not know that list and lists such an item at Coflnet's price.
It should leave them where TPM leaves them, and the Items tab should say why they lie there.

Effort S. Risk: none; it lists less than before.

### 36. The same word for the same thing

The reviews found the same thing under several names: the total is "Total", "worth" and "End
value"; an account that is away is "Not online" or "Offline"; a hold is lifted by "Flip again"
or "Buy again"; "Update" and "Update everything" do the same. "Profit" is the growth of the
worth on one card and what sales earned on another. One pass over the words, and a short list
of them in the README.

Effort S. No risk.

## The leaderboard, further

The Leaderboard tab ranks the best flips, the items and the accounts. What it could show next,
from what is already counted or nearly so.

### 37. The worst flips, next to the best

The ten sales that lost most in the period, with item, finder and how long they lay. The best
flips are pleasant to look at; the worst ones say what to block on Coflnet. A second list under
the first, or one switch on its card ("Most profitable" / "Biggest losses").

Effort S: the server keeps a second list of ten per day. No risk.

### 38. Finders for the period that is chosen

The Statistics page ranks the finders over 30 days and nothing else. With the period switch of
the leaderboard (today, 7 days, 30 days, all time) the same table answers "which finder earned
this week" and "which one lost since I changed the settings".

Effort S. No risk.

### 39. The hours that earn

Profit by hour of the day, as one strip of 24 fields over the period chosen: when the bot earns
and when it only pays fees. It is the number a planned restart, a pause at night or a second
account in another time zone would be decided by.

Effort M: sales are counted per day so far, not per hour. No risk.

### 40. A new record, told on Discord

A message when a flip beats the best one there ever was, or a day ends as the best day: item,
profit, how long it took. Off by default; one line, no ping.

Effort S. No risk.

### 41. The best flips on the public report

The public report shows sums and charts and no names. The five best flips of the period (item,
profit, time to sell) fit that: an item's name gives away nothing about the account.

Effort S. Risk: low; it is one more thing strangers can read, and has a switch of its own.

---

## Built from the last list

For the record, what was on this list before and exists now:

- **The leaderboard**: a tab of its own with the most profitable flips, the items flipped most
  and the ones that earned most, the best day and the quickest flip, for today, a week, a month
  or all time; with several accounts each one next to the others.
- **A third reading of the new code for security**, and what it found fixed: a sign-in that was
  under way while the password was changed kept its session, a passkey wrote itself back after
  a new password removed it, anybody could push the owner's sign-in challenge out, the lock
  file was committed from a job that runs other people's install scripts, and a piped
  `update.sh` could be made to run an installer lying in the current folder.
- **Why no flips arrive**: the Coflnet page counts what became of the last hour's flips (sent,
  blocked by your settings, bought, lost to somebody faster) and says what the numbers mean.
- **Passkeys**: sign in with a fingerprint, a face or a security key; added with the password,
  bound to the address they were made at.
- **The real menus, with one switch**: the bot records the menus it opens for half an hour, and
  the dashboard hands them out as one archive without anybody's name in it.
- **The browser check is strict and presses things**: a layout finding fails the build, and
  pages are looked at after something was pressed or went wrong.
- **Where an account is**: its island, the hub, a lobby or limbo, read off its scoreboard.
- **A total that is not of this moment says so**: "as of 14:32, not online", "auctions not
  read yet".
- **A second round of reviews** (security, every number, what slows buying, every flow of the
  pages), each by an independent reading, and what they found fixed: an installer that could be
  made to install somebody else's program, auctions counted twice in the total, a menu left
  open that stopped all buying, bids claimed in a loop, a verification bid anybody in Coflnet's
  chat could start, and an account switch that left the buttons on the wrong account.

- **Real profit per flip**: what each sale earned after fees and cost, per day and per finder.
- **Worth over time**: purse plus auctions as a line over 2, 30 or 90 days.
- **Price cuts** for auctions that do not sell, by hand or on a schedule, with a floor.
- **Menu recorder** (`/nt record`), and checks that run against the recordings.
- Also: one command and one button that update everything, a dashboard of a few places with a
  lean Overview, the phone layout and the installable app.
- **Several accounts**, each a bot of its own, with all of them together on the Overview.
- **Flipping time** to the second, and profit per hour of it, over the line of the worth.
- **Screenshots**: what the bot has on its screen, every quarter of an hour and on a button.
- **Coflnet**: a sign-in that is picked up and verified by itself, and plans and slots moved
  between accounts from the dashboard.
- **The public report**: numbers and charts without names, on a page without login, as a PDF.
- **The danger zone**: reset one kind of data, or all of it with the password.
- **Liquidate**: sell out account by account until everything is sold or an amount is reached,
  with the bots on hold meanwhile; and a **Collect** button on the Items tab while sold
  auctions wait.
- **Upkeep**: after every start and every quarter of an hour the bot collects, claims its
  bids, relists and lists what it bought; **Sell regularly** per account and for all.
- **The worth follows the money**: coins that are bid and what was bought and not listed yet
  count, so a purchase is no dip.
- **The booster cookie**: the next one is got while the last still runs, and an account
  without one says "Action required".
- Every page is opened in a real browser before a release, at the size of a desktop and of a
  phone, and its layout measured; the pictures are kept on the branch `dashboard-pages`, and
  were looked at page by page once, which found and fixed some forty faults of placement.
- **A security review** of the dashboard, by reading all of its server and by a second,
  independent pass: no way past the sign-in was found. Fixed: live connections that outlived
  their session, requests that crashed a handler, connections that could be used up, the
  sign-in lock (IPv6, and a way out for the owner), plain http through the tunnel, exact flip
  counts in the public report, lines from outside that could pose as the bot's own, and
  build code that ran with the right to publish.
- The upkeep tells on the Overview when one of its steps keeps failing in the game.
- The dashboard's script is run before every release (in jsdom, against recorded answers).
