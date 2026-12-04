# TPM

The Hypixel SkyBlock auction flipper that nijasc-tpm supervises. It is a Node.js program built on
[mineflayer](https://github.com/PrismarineJS/mineflayer) that takes its flips from
[Coflnet](https://sky.coflnet.com).

This folder is a copy of [IcyHenryT/TPM-rewrite](https://github.com/IcyHenryT/TPM-rewrite), taken at
commit [`7b51635`](https://github.com/IcyHenryT/TPM-rewrite/commit/7b51635ccaa10a1d034ca6d8460c04397367f0f2)
(11 October 2025, its release 0.9.0), which is the last change the original received. It is kept
here so that it can be fixed and released together with nijasc-tpm.

## Licence

TPM is © IcyHenryT and licensed under the **GNU Affero General Public License v3** ([LICENSE](LICENSE)).
Everything in this folder, including the changes made here, stays under that licence. The rest of
the repository (nijasc-tpm itself) is MIT licensed; it only starts TPM as a separate program.

## What is different from the original

Changes are made in ordinary commits with the scope `tpm` (`fix(tpm): …`), so
`git log -- tpm` shows all of them. So far:

- **The remote backend is off unless you configure one.** The original connects to
  `ws://104.245.104.234:1241` on every start: unencrypted, to a rented server that no longer
  answers. Whoever answers on that address receives your Discord webhook and can control the bot
  (start and stop it, buy any auction, type into its chat). The connection is now only made when
  `backend` in `config.json5` names a server (`ws://…` or `wss://…`). Without one, nothing is sent
  and nothing is queued.
- **Minecraft 26.3** instead of 1.8.9 (see [State](#state)).
- **Built for Node.js 22** (the original targeted Node.js 18, which the packaging tool no longer
  supports).
- **A statistics line every half minute**, `[TPM] Stats <account> tps=19.98 lag=3`: how fast the
  server ticks and how late TPM's own timers fire (`TPM-bot/Telemetry.js`). nijasc-tpm shows both
  on the Network tab of its dashboard and keeps the line out of the console.

- **Coflnet's verification bid.** Coflnet asks an account it does not know to prove itself by
  "bidding 868 on a random auction". TPM places that one bid by itself
  (`TPM-bot/Verify.js`): exactly the amount Coflnet named, on an auction without bids that starts
  at or below it, and only after the menu and the confirmation both show that amount.
  `"autoVerify": false` switches it off.
- **Data for the dashboard** (`TPM-bot/Panel.js`): purse, inventory with Coflnet's prices, the
  account's own auctions and Coflnet's flip settings, written to `SavedData/panel-<account>.json`
  every quarter of a minute. And the commands behind the dashboard's buttons: `/nt refresh`,
  `/nt relist`, `/nt sell all`, `/nt sell <slot:id> …`.
- **A line per flip** with what the chat message does not say,
  `[TPM] Flip bought tag=HYPERION auction=… price=… target=… profit=…`, for the picture and the
  link on the dashboard. nijasc-tpm keeps it out of the console.
- **What a flip really earned** (`TPM-bot/Ledger.js`). TPM writes down what it paid for each
  item it lists, in `SavedData/ledger-<account>.json`, and when the item sells the flip line
  says so: `[TPM] Flip sold … price=… paid=… real=… held=… finder=…`, where `real` is the price
  minus Hypixel's fees minus the cost. A sale that happened while the bot was away is reported
  as `Flip collected` when its coins are collected on the next start. The ledger only counts;
  it never clicks.
- **Price cuts for auctions that do not sell** (`priceCuts` in `config.json5`, and `/nt cut <id>`):
  the auction is taken back and the item listed again cheaper. The next price comes from one
  place, `planCut` in `TPM-bot/Ledger.js`, which never goes below 500 coins, never cuts more
  often than `maxCuts`, and unless `allowLoss` is set never goes to a price at which the flip
  loses coins once the fee for the new listing is paid. Off as delivered (`afterHours: 0`).
- **Menus can be recorded** (`TPM-bot/Recorder.js`): `/nt record /ah` opens a menu with that
  command and writes it down exactly as the server sent it; `/nt record on` does so for every
  menu the bot opens. The files land in `SavedData/menus/` and, copied into
  [`test/menus/`](test/menus), become what the checks run against.
- **A stuck bot frees itself.** A state that has not changed for two minutes (four while getting
  ready) is cleared and the open menu closed. Before, a menu that never opened left the bot in
  "expired" or "getting ready" until it was restarted, and it bought nothing meanwhile.
- **The start-up check runs once.** Every change of server started it again; two at a time
  clicked through each other's menus and the loser switched relisting off.
- **An account can be named in full on the console** (`Name /stats`), with one account and with
  several. The short prefixes still work.

Not copied: the original's committed `node_modules` (the dependencies are installed from
`package-lock.json` instead) and its `SavedData` folder.

## State

Hypixel only lets recent Minecraft versions into SkyBlock, and raises the oldest one it accepts
every few months: 26.1 or later until December 2026, 26.2 or later since. The original joined
as 1.8.9; this copy joins as **26.3**, the newest release, which leaves the most time until the
next such change. Everything that arrives differently on the current protocol is handled in one
file, [`TPM-bot/Compat.js`](TPM-bot/Compat.js), so the rest of TPM reads windows, items and chat
the way it always did:

| What | On 1.8 | Now |
| --- | --- | --- |
| Window titles | JSON strings | text components (NBT) |
| Item names and lore | the item's NBT tag, `display.Name` and `display.Lore` | the components `custom_name` and `lore` |
| SkyBlock item data | the NBT tag `ExtraAttributes` | the component `custom_data` |
| Messages from the server | arrive as `chat` | arrive as `system` |
| Clicks | an action number, confirmed by the server | the window's state id |
| Sign input (prices, hours, bank amounts) | a JSON line at a guessed position | plain text at the position the server names |
| Beds and glass panes in menus | one item each | one item per colour |
| Kick reasons | JSON strings | text components (NBT) |

No release of the libraries below TPM knows 26.3 yet; the work for it exists as pull requests
that are not merged. TPM is built from exactly those, each named by its commit (see
[Moving to a newer Minecraft version](#moving-to-a-newer-minecraft-version)).

`test/compat.test.js` checks this layer with Node's own test runner, and pushes the packets TPM
writes itself (clicks, sign input) through the real protocol definition of that version.
`test/verify.test.js` and `test/panel.test.js` play Hypixel's menus to the verification bid and
to the dashboard's commands, and check above all what they refuse to do when a menu is not what
it must be. `test/ledger.test.js` checks the arithmetic of fees and profit. CI runs all of them
before every build; a failure stops the build.

Those played menus are written from memory of what Hypixel's menus look like. A wrong memory
passes the check and fails on the server. `test/menus.test.js` therefore runs TPM's readers
over every file in [`test/menus/`](test/menus), which are meant to be recordings of the real
thing (`/nt record`). Right now that folder holds one example written by hand; each real
recording that replaces it turns a belief into a check.

What those checks cannot show is how Hypixel itself behaves towards a client of this version:
whether its items carry their data where expected, whether a menu still answers a click the
same way. That only shows on the server:

- **Seen working on Hypixel as 26.1** (releases 2.2.1 to 2.10.1, December 2026): logging in,
  reaching the island, reading the scoreboard, the Coflnet connection, buying, listing, selling
  and collecting.
- **Not yet seen on Hypixel as 26.3.** What changed between the two versions is how the game
  writes some packets (teams, entity movement, light, sign input, the teleport answer); what
  Hypixel's menus hold did not depend on the version before. The libraries' own tests pass
  against a plain 26.3 server. The first run on Hypixel shows the rest.
- **Never seen on the server:** the verification bid. It stops and says what the menu looked
  like when it is not what was expected.

Listing is guarded the way it always was: before an auction is confirmed, TPM reads the price and
duration back from the menu and stops if they are not what it typed.

## Moving to a newer Minecraft version

When Hypixel stops accepting the version TPM joins as, it says so in the lobby (`You must be
using Minecraft Version … or later to play SkyBlock!`); nijasc-tpm stops TPM on that line and
waits for a newer TPM. Making one is mostly a matter of versions, in four places:

| Where | What |
| --- | --- |
| `TPM-bot/Compat.js` | `MINECRAFT_VERSION`, the version TPM joins as. The tests read it from there |
| `package.json` | mineflayer, `minecraft-protocol` and, under `overrides`, `prismarine-chunk` and `prismarine-physics`: each a release that knows the version, or else the commit of the pull request that teaches it |
| `tools/minecraft-data.sh` | The commit of [minecraft-data](https://github.com/PrismarineJS/minecraft-data) that has `data/pc/<version>`. npm runs the script after every install; it puts that data into the installed package |
| `package-lock.json` | Delete it together with a change to `package.json`: the build resolves the versions again and CI commits the new file |

Where to look: the newest release is in Mojang's
[version list](https://piston-meta.mojang.com/mc/game/version_manifest_v2.json). The
PrismarineJS projects get a pull request named after each new version ("26.3") in
minecraft-data, node-minecraft-protocol and mineflayer, usually months before a release of them
carries it; the pull requests name each other and say how their own tests install the set.
Read what the commits change before naming them here, and name commits, never branches.

Then compare the packets TPM writes itself, `window_click` and `update_sign`, between the old
and the new `protocol.json`; everything else goes through mineflayer. `test/compat.test.js`
fails in CI when one of the libraries does not know the version or when one of those two
packets no longer fits.

Once releases of all of them carry the version: back to plain version numbers in
`package.json`, and `tools/minecraft-data.sh` with its `postinstall` line can go.

For 26.3 the set is: minecraft-data pull request 1345, node-minecraft-protocol 1553, mineflayer
4206 (the commit TPM used for 26.1 plus seventeen more), prismarine-chunk 347 and
prismarine-physics 145.

## Working on it

```bash
cd tpm
npm ci                    # the exact dependency versions from package-lock.json, then the data
                          # of the Minecraft version (tools/minecraft-data.sh; needs git)
npm test                  # everything in test/
node index.js             # runs in the current folder: reads ./config.json5, writes ./logs
```

Run it from a scratch folder with its own `config.json5`, not from your bot folder.

A release of this repository builds TPM into one Linux program and attaches it as
`TPM-rewrite-linux`; nijasc-tpm downloads that. The same build runs for every push and pull
request, and its result can be downloaded from the run's page (artifact `TPM-rewrite-linux`):

```bash
npm ci
npx @yao-pkg/pkg@6 . --targets node22-linux-x64 --compress GZip --output TPM-rewrite-linux
```

When a dependency in `package.json` changes, delete `package-lock.json` in the same commit: the
build then resolves the versions and CI commits the new lock file to `main` by itself.

nijasc-tpm reads what TPM prints (see `nijasc_tpm/detectors.py` and `nijasc_tpm/stats.py`). When
you change a line TPM prints, look there too; `tests/fake_tpm.py` prints the same lines for the
test-suite.
