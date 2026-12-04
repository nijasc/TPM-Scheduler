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
- **Built for Node.js 22** (the original targeted Node.js 18, which the packaging tool no longer
  supports).
- **A statistics line every half minute**, `[TPM] Stats <account> tps=19.98 lag=3`: how fast the
  server ticks and how late TPM's own timers fire (`TPM-bot/Telemetry.js`). nijasc-tpm shows both
  on the Network tab of its dashboard and keeps the line out of the console.

Not copied: the original's committed `node_modules` (the dependencies are installed from
`package-lock.json` instead) and its `SavedData` folder.

## State

TPM still joins Hypixel as Minecraft **1.8.9**. Hypixel now requires Minecraft 26.1 or later for
SkyBlock, so TPM reaches the lobby but is not let into SkyBlock, and nijasc-tpm stops it and says
so. Making it speak the current version means moving to a current mineflayer and rewriting the
places that depend on how 1.8 sent things:

| Where | What depends on 1.8 |
| --- | --- |
| `TPM-bot/bot.js` | the version itself; the sign packet used to type prices |
| `TPM-bot/packets.js` | hand-written `chat`, `window_click` and `transaction` packets |
| `TPM-bot/AutoBuy.js` | reacting to the raw `open_window` packet and clicking ahead of the window |
| `TPM-bot/RelistHandler.js`, `TpmSocket.js`, `TPM-bot/Utils.js` | item names, lore and SkyBlock data read from 1.8 item NBT |
| `TPM-bot/AutoIsland.js`, `TPM-bot/CoflWs.js`, `TPM-bot/bot.js` | the scoreboard layout |

Coflnet's account verification (a bid of a given amount, which TPM attempts by itself) also only
works once the bot is in SkyBlock.

## Working on it

```bash
cd tpm
npm ci                    # the exact dependency versions from package-lock.json
node index.js             # runs in the current folder: reads ./config.json5, writes ./logs
```

Run it from a scratch folder with its own `config.json5`, not from your bot folder.

A release of this repository builds TPM into one Linux program and attaches it as
`TPM-rewrite-linux`; nijasc-tpm downloads that. The same build runs for every pull request:

```bash
npm ci
npx @yao-pkg/pkg@6 . --targets node22-linux-x64 --output TPM-rewrite-linux
```

nijasc-tpm reads what TPM prints (see `nijasc_tpm/detectors.py` and `nijasc_tpm/stats.py`). When
you change a line TPM prints, look there too; `tests/fake_tpm.py` prints the same lines for the
test-suite.
