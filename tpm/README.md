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
- **Minecraft 26.1** instead of 1.8.9 (see [State](#state)).
- **Built for Node.js 22** (the original targeted Node.js 18, which the packaging tool no longer
  supports).
- **A statistics line every half minute**, `[TPM] Stats <account> tps=19.98 lag=3`: how fast the
  server ticks and how late TPM's own timers fire (`TPM-bot/Telemetry.js`). nijasc-tpm shows both
  on the Network tab of its dashboard and keeps the line out of the console.

Not copied: the original's committed `node_modules` (the dependencies are installed from
`package-lock.json` instead) and its `SavedData` folder.

## State

Hypixel requires Minecraft 26.1 or later for SkyBlock. The original joined as 1.8.9; this copy
joins as **26.1**. Everything that arrives differently on the current protocol is handled in one
file, [`TPM-bot/Compat.js`](TPM-bot/Compat.js), so the rest of TPM reads windows, items and chat
the way it always did:

| What | On 1.8 | On 26.1 |
| --- | --- | --- |
| Window titles | JSON strings | text components (NBT) |
| Item names and lore | the item's NBT tag, `display.Name` and `display.Lore` | the components `custom_name` and `lore` |
| SkyBlock item data | the NBT tag `ExtraAttributes` | the component `custom_data` |
| Messages from the server | arrive as `chat` | arrive as `system` |
| Clicks | an action number, confirmed by the server | the window's state id |
| Sign input (prices, hours, bank amounts) | a JSON line at a guessed position | plain text at the position the server names |
| Beds and glass panes in menus | one item each | one item per colour |
| Kick reasons | JSON strings | text components (NBT) |

mineflayer is pinned to the commit of its main branch that can read scoreboards and window titles
on 26.1 (its last release on npm, 4.39.0, cannot); `package.json` names that commit.

`test/compat.test.js` checks this layer with Node's own test runner, and pushes the packets TPM
writes itself (clicks, sign input) through the real 26.1 protocol definition. CI runs it before
every build; a failure stops the build.

What those checks cannot show is how Hypixel's own menus behave on 26.1: whether its items carry
their data where expected, whether a menu still answers a click the same way. That only shows on
the server. Listing is guarded the way it always was: before an auction is confirmed, TPM reads
the price and duration back from the menu and stops if they are not what it typed.

## Working on it

```bash
cd tpm
npm ci                    # the exact dependency versions from package-lock.json
npm test                  # the checks of TPM-bot/Compat.js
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
