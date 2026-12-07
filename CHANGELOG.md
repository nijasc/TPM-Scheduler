# Changelog

## [2.27.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.26.0...v2.27.0) (2026-12-07)


### Features

* **dashboard:** a Nodes page beside the Overview ([e0945f6](https://github.com/nijasc/TPM-Scheduler/commit/e0945f602001097f473876dabb43b5ec1c2767cd))
* **nodes:** several servers, one main, and nodes set up with one command ([943b78c](https://github.com/nijasc/TPM-Scheduler/commit/943b78cb7b5511da8654a65a1a3d7603f3f27d85))

## [2.26.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.25.0...v2.26.0) (2026-12-06)


### Features

* **settings:** TPM is restarted every six hours instead of every hour ([2d5c810](https://github.com/nijasc/TPM-Scheduler/commit/2d5c810cfefa0580e44bc8741cf50d37fa7619b9))
* **watchdog:** a bot that is online and cannot flip is restarted ([20417eb](https://github.com/nijasc/TPM-Scheduler/commit/20417ebe79c4acfdaba999b7c4efef21e79cf718))
* **watchdog:** TPM is restarted when its memory grows past a limit ([d839680](https://github.com/nijasc/TPM-Scheduler/commit/d8396806c47d8c3a84948dd6c94438a77d7a74f1))


### Bug Fixes

* **accounts:** removing the first account takes its leaderboard with it ([8742617](https://github.com/nijasc/TPM-Scheduler/commit/87426176b4a1a0a2f3b3396da86e117f9106d69b))
* **dashboard:** the hint of an item's profit says what one sale earned ([8c876f2](https://github.com/nijasc/TPM-Scheduler/commit/8c876f2e020adb7de05cff2f4c2a2b3d620677ea))
* **dashboard:** the leaderboard on a phone keeps its periods together and item names whole ([6436446](https://github.com/nijasc/TPM-Scheduler/commit/643644666be3004bfde1425380b9349a7118f80b))
* **dashboard:** the leaderboard says "more than" where it let items go, and fits a narrow window ([02f433a](https://github.com/nijasc/TPM-Scheduler/commit/02f433a41f77bf4d8a402b3e616cc7e0d268551f))

## [2.25.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.24.0...v2.25.0) (2026-12-06)


### Features

* **dashboard:** a Leaderboard tab with the best flips, items and accounts ([6833a15](https://github.com/nijasc/TPM-Scheduler/commit/6833a15a899afb2227a4a78fde39eaad8b7ed27f))
* **dashboard:** a switch records the game's menus, and a button downloads them ([4d51728](https://github.com/nijasc/TPM-Scheduler/commit/4d5172832f033b2ca09bc50c75e073920748fcfa))
* **dashboard:** a total that is not of this moment says so ([bd597b1](https://github.com/nijasc/TPM-Scheduler/commit/bd597b1130d459f0288893e7def11b45b1e08f38))
* **stats:** the best flips, items and days are kept for a leaderboard ([3bcf94d](https://github.com/nijasc/TPM-Scheduler/commit/3bcf94dc064f6a00a5b064842cc619a2c6635345))
* the game's menus are recorded with one request and handed out as one archive ([a6e833b](https://github.com/nijasc/TPM-Scheduler/commit/a6e833b67ff8805eb15ba8e6fffe57cfc506180b))


### Bug Fixes

* **dashboard:** "1,500k" is asked for again instead of being read as 1,500 coins ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** a button pressed right after typing an amount is pressed ([27406e4](https://github.com/nijasc/TPM-Scheduler/commit/27406e44afc913156abf792deee4ef618c55f7e2))
* **dashboard:** a page that could not be loaded says so and offers to try again ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** a page that lost the server asks again until it answers ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** a picture asked for under another account is not shown under this one ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** a question starts with the cursor on Cancel, keeps the keyboard inside and takes Enter in its field ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** a switch the server refused goes back to what is ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** an account is shown only once the server has answered for it ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** changing the account forgets what was loaded for the one before ([27406e4](https://github.com/nijasc/TPM-Scheduler/commit/27406e44afc913156abf792deee4ef618c55f7e2))
* **dashboard:** Enter in a question's first field goes to the next one, not to the answer ([27406e4](https://github.com/nijasc/TPM-Scheduler/commit/27406e44afc913156abf792deee4ef618c55f7e2))
* **dashboard:** on a phone the three figures of an account stand on one line ([7cabdf8](https://github.com/nijasc/TPM-Scheduler/commit/7cabdf88f862d61ca05f748d318246b28e54973c))
* **dashboard:** the console empties its field when Enter is pressed, and keeps its filter ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** the menus card asks again when the page is opened, and the Items page says "not online" too ([27406e4](https://github.com/nijasc/TPM-Scheduler/commit/27406e44afc913156abf792deee4ef618c55f7e2))
* **dashboard:** the Microsoft code is not repeated in the account's row under the alert that has it ([7cabdf8](https://github.com/nijasc/TPM-Scheduler/commit/7cabdf88f862d61ca05f748d318246b28e54973c))
* **dashboard:** the sign-in button is not left switched off when the session cookie was not kept ([27406e4](https://github.com/nijasc/TPM-Scheduler/commit/27406e44afc913156abf792deee4ef618c55f7e2))
* **dashboard:** the sign-in form is not emptied by requests that come back late ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **dashboard:** the theme button, a renamed account and the passkeys card no longer empty the forms on the page ([5c49924](https://github.com/nijasc/TPM-Scheduler/commit/5c499243126a0716d97915db5b2e0e2f5e62c977))
* **security:** a new password ends every sign-in that was under way ([3bf40d5](https://github.com/nijasc/TPM-Scheduler/commit/3bf40d568058dfd6772fa1a6ae0ec416543f8936))
* **security:** a number too large to be one is refused like Infinity ([206e4b8](https://github.com/nijasc/TPM-Scheduler/commit/206e4b84228e7411095ffb517d7c541907859ec2))
* **security:** the menus archive leaves out players' skins and files that are no menu ([5278682](https://github.com/nijasc/TPM-Scheduler/commit/52786826613e6d52109289c92d6980c9121fd4e8))
* **setup:** a piped installer takes nothing from the folder somebody stands in ([04c01ce](https://github.com/nijasc/TPM-Scheduler/commit/04c01ce95ecc9e75030768a00b9c392c34d9e9ac))
* **setup:** root does not follow a link somebody else made to the bot's folder ([6a01018](https://github.com/nijasc/TPM-Scheduler/commit/6a010187059be40c277e1ab9e167f40249ca3927))
* **tpm:** recording menus stays out of the way of a purchase ([a6e833b](https://github.com/nijasc/TPM-Scheduler/commit/a6e833b67ff8805eb15ba8e6fffe57cfc506180b))

## [2.24.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.23.0...v2.24.0) (2026-12-06)


### Features

* **dashboard:** sign in with a passkey, and look after passkeys under Settings ([6e2de60](https://github.com/nijasc/TPM-Scheduler/commit/6e2de60207ba0a67bb9057f8996c243e96ff4c66))
* **dashboard:** the Coflnet page says why no flips arrive ([9a54e88](https://github.com/nijasc/TPM-Scheduler/commit/9a54e88ba8d523e252a036780a3c1cb092a0153b))
* the dashboard's server takes a passkey in the place of the password ([1a30037](https://github.com/nijasc/TPM-Scheduler/commit/1a30037a5fac3ddb27f6a7652462913286cee728))
* the scheduler counts what became of the flips of the last hour ([ed8755a](https://github.com/nijasc/TPM-Scheduler/commit/ed8755ab3c321a3641d3de2d3e6a25cbfe5c50ae))


### Bug Fixes

* a bot with several accounts is counted while one of them is away ([045faef](https://github.com/nijasc/TPM-Scheduler/commit/045faef94a62df924ec760772d20f5a197a5d2f8))
* a Coflnet session TPM makes up at its first start is kept out of the console ([56b3780](https://github.com/nijasc/TPM-Scheduler/commit/56b37803cf6314ffe7dc2fa180db477e5ada8bc0))
* a download GitHub publishes no checksum for is not used ([80fa21c](https://github.com/nijasc/TPM-Scheduler/commit/80fa21c7f07c88c376d1c63fa7892f772696626b))
* a name, an id or an address that ends in a line break is not a valid one ([aca85de](https://github.com/nijasc/TPM-Scheduler/commit/aca85de2372b2b6ad6513173c5f18bd43574b850))
* a worth sample is the middle one of three looks ([4e37f32](https://github.com/nijasc/TPM-Scheduler/commit/4e37f328f14cddd621d93e91af76495f81eee05c))
* account names from the config carry nothing a terminal would act on ([56b3780](https://github.com/nijasc/TPM-Scheduler/commit/56b37803cf6314ffe7dc2fa180db477e5ada8bc0))
* an account without a history is not all profit when all accounts are shown ([3cea91b](https://github.com/nijasc/TPM-Scheduler/commit/3cea91b44ca7f02f833185b766ef6880a94d48bd))
* an auction of a co-op counts once over the accounts that share it ([6d1c424](https://github.com/nijasc/TPM-Scheduler/commit/6d1c424d39b34f9eb3e4b1b556701c757c6b3bef))
* **dashboard:** a request made to trip the server gets an answer, and the log one line ([56b3780](https://github.com/nijasc/TPM-Scheduler/commit/56b37803cf6314ffe7dc2fa180db477e5ada8bc0))
* **installer:** a program laid next to the installer in a shared folder is not installed ([316aebf](https://github.com/nijasc/TPM-Scheduler/commit/316aebf6af7c01b410f7cddfbdbbb2393c226dfb))
* **installer:** GitHub not answering no longer installs the unreleased version ([80fa21c](https://github.com/nijasc/TPM-Scheduler/commit/80fa21c7f07c88c376d1c63fa7892f772696626b))
* profit over 7 and 30 days counts every day once when the clocks change ([243ccb7](https://github.com/nijasc/TPM-Scheduler/commit/243ccb7c95547663e87c1707a63733b6836bd7bf))
* **report:** the public report's sums are rounded once ([3cea91b](https://github.com/nijasc/TPM-Scheduler/commit/3cea91b44ca7f02f833185b766ef6880a94d48bd))
* the total counts every item once ([6d1c424](https://github.com/nijasc/TPM-Scheduler/commit/6d1c424d39b34f9eb3e4b1b556701c757c6b3bef))
* **tpm:** a login token given in the place of a name is not written to the log ([43bfd01](https://github.com/nijasc/TPM-Scheduler/commit/43bfd01d1cec4336cf3e6246300b2523cca736b6))
* **tpm:** a menu left open with nothing going on is closed ([57ec6aa](https://github.com/nijasc/TPM-Scheduler/commit/57ec6aa21f01e2f86a138342558c085afc346c20))
* **tpm:** a message from Coflnet that cannot be read no longer ends the program ([43bfd01](https://github.com/nijasc/TPM-Scheduler/commit/43bfd01d1cec4336cf3e6246300b2523cca736b6))
* **tpm:** an item first listed through "/nt sell" keeps what it cost ([57ec6aa](https://github.com/nijasc/TPM-Scheduler/commit/57ec6aa21f01e2f86a138342558c085afc346c20))
* **tpm:** claiming bids stops when it changes nothing ([57ec6aa](https://github.com/nijasc/TPM-Scheduler/commit/57ec6aa21f01e2f86a138342558c085afc346c20))
* **tpm:** on hold nothing is bought, however the auction was opened ([43bfd01](https://github.com/nijasc/TPM-Scheduler/commit/43bfd01d1cec4336cf3e6246300b2523cca736b6))
* **tpm:** only Coflnet's own request starts a verification bid ([ba7d5c3](https://github.com/nijasc/TPM-Scheduler/commit/ba7d5c3b604082c9bdce204b2ef2f29f52e21278))
* **tpm:** the Coflnet connection is never moved to an address in the clear ([43bfd01](https://github.com/nijasc/TPM-Scheduler/commit/43bfd01d1cec4336cf3e6246300b2523cca736b6))
* **tpm:** what TPM lists, takes back and collects is written down once ([57ec6aa](https://github.com/nijasc/TPM-Scheduler/commit/57ec6aa21f01e2f86a138342558c085afc346c20))
* **tpm:** without a booster cookie the auction house is not asked for ([57ec6aa](https://github.com/nijasc/TPM-Scheduler/commit/57ec6aa21f01e2f86a138342558c085afc346c20))
* what stands in the place of TPM's files stops nothing ([274510c](https://github.com/nijasc/TPM-Scheduler/commit/274510c13e9e7a150b1877703e52de4eb0d22dea))
* what waits to be collected counts with what will arrive ([6d1c424](https://github.com/nijasc/TPM-Scheduler/commit/6d1c424d39b34f9eb3e4b1b556701c757c6b3bef))

## [2.23.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.22.1...v2.23.0) (2026-12-06)


### Features

* **dashboard:** each account on the Overview says where it is in the game ([b52d7a8](https://github.com/nijasc/TPM-Scheduler/commit/b52d7a86da54ffaaea5834b62961af7235a9d397))
* the scheduler knows where each account is in the game ([ab79527](https://github.com/nijasc/TPM-Scheduler/commit/ab7952776a02e234e8741f002035686aeb4ae9c7))


### Bug Fixes

* nothing ([6f6b130](https://github.com/nijasc/TPM-Scheduler/commit/6f6b130da8746b5eb10bf2d2e6c4543ee8be8547))

## [2.22.1](https://github.com/nijasc/TPM-Scheduler/compare/v2.22.0...v2.22.1) (2026-12-06)


### Bug Fixes

* a line from outside cannot pose as one of the bot's own ([d290d9f](https://github.com/nijasc/TPM-Scheduler/commit/d290d9f134d3ee648bd7d972808531f9bfd40c03))
* secrets the scheduler knows are taken out of the console ([d290d9f](https://github.com/nijasc/TPM-Scheduler/commit/d290d9f134d3ee648bd7d972808531f9bfd40c03))
* **tpm:** what another Coflnet user writes is printed as one line ([74af13f](https://github.com/nijasc/TPM-Scheduler/commit/74af13fadac20bb51c190c1b9f59612ef4b4cf67))

## [2.22.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.21.2...v2.22.0) (2026-12-06)


### Features

* **dashboard:** a step of the upkeep that keeps failing is told on the Overview ([4c6483e](https://github.com/nijasc/TPM-Scheduler/commit/4c6483e1d15085dc1d5cd3a7a83f263a21533360))
* the upkeep knows how its steps went, and tells the ones that keep failing ([ee684ea](https://github.com/nijasc/TPM-Scheduler/commit/ee684ea56ca02a2ebab1cf218748e20defb7253f))


### Bug Fixes

* **dashboard:** a live connection ends with its session ([a492068](https://github.com/nijasc/TPM-Scheduler/commit/a49206819c4f434aedfc3cf484156c252cb4caf5))
* **dashboard:** a visitor cannot use up the server's connections ([a492068](https://github.com/nijasc/TPM-Scheduler/commit/a49206819c4f434aedfc3cf484156c252cb4caf5))
* **dashboard:** a webhook typed into the config as text has to be a Discord webhook ([a492068](https://github.com/nijasc/TPM-Scheduler/commit/a49206819c4f434aedfc3cf484156c252cb4caf5))
* **dashboard:** an address reached over HTTPS is HTTPS-only from then on ([13a14c9](https://github.com/nijasc/TPM-Scheduler/commit/13a14c92710e5b27b5c9e885fa994e8f4cfb963e))
* **dashboard:** answers are not kept by a cache unless they say how long ([13a14c9](https://github.com/nijasc/TPM-Scheduler/commit/13a14c92710e5b27b5c9e885fa994e8f4cfb963e))
* **dashboard:** coins are written the same way at every size ([4c6483e](https://github.com/nijasc/TPM-Scheduler/commit/4c6483e1d15085dc1d5cd3a7a83f263a21533360))
* **dashboard:** malformed requests are answered, not left to crash ([a492068](https://github.com/nijasc/TPM-Scheduler/commit/a49206819c4f434aedfc3cf484156c252cb4caf5))
* **dashboard:** plain http through the tunnel is sent on to https ([a492068](https://github.com/nijasc/TPM-Scheduler/commit/a49206819c4f434aedfc3cf484156c252cb4caf5))
* **dashboard:** small things from the last look at the pages ([4c6483e](https://github.com/nijasc/TPM-Scheduler/commit/4c6483e1d15085dc1d5cd3a7a83f263a21533360))
* **dashboard:** the Network charts show the period that is chosen ([4c6483e](https://github.com/nijasc/TPM-Scheduler/commit/4c6483e1d15085dc1d5cd3a7a83f263a21533360))
* **dashboard:** the server that may control the bot cannot be set from the dashboard ([13a14c9](https://github.com/nijasc/TPM-Scheduler/commit/13a14c92710e5b27b5c9e885fa994e8f4cfb963e))
* **dashboard:** the sign-in lock counts IPv6 by network, and the owner can lift it ([a492068](https://github.com/nijasc/TPM-Scheduler/commit/a49206819c4f434aedfc3cf484156c252cb4caf5))
* **report:** the bar over a name can be seen on a dark page ([5febcb6](https://github.com/nijasc/TPM-Scheduler/commit/5febcb6349dacf62c2e4be3abfea3c8e04e2c5aa))
* **report:** the public report no longer says exactly how many flips there were ([9d6bbfd](https://github.com/nijasc/TPM-Scheduler/commit/9d6bbfd89e0972ff0ff0939b60c3b735d0712505))
* **tpm:** the Coflnet session is only ever sent to Coflnet ([625a00c](https://github.com/nijasc/TPM-Scheduler/commit/625a00ca8ca2fda038548a94f76f5d96a4c5bda9))

## [2.21.2](https://github.com/nijasc/TPM-Scheduler/compare/v2.21.1...v2.21.2) (2026-12-06)


### Bug Fixes

* **dashboard:** rows of numbers use a phone's width ([90b2a8b](https://github.com/nijasc/TPM-Scheduler/commit/90b2a8b7a1cb8a1a3e7b0234670e74a5a3ebe2dd))
* **dashboard:** the auctions on the Items tab show their names on a phone ([90b2a8b](https://github.com/nijasc/TPM-Scheduler/commit/90b2a8b7a1cb8a1a3e7b0234670e74a5a3ebe2dd))
* **dashboard:** what a last look at every page still found ([2029953](https://github.com/nijasc/TPM-Scheduler/commit/2029953dfcaaad041080abe4d4a3aaa234d7a7b2))
* **dashboard:** what the second look at the pictures still found ([90b2a8b](https://github.com/nijasc/TPM-Scheduler/commit/90b2a8b7a1cb8a1a3e7b0234670e74a5a3ebe2dd))
* **report:** its charts can be read on a phone ([1dadeb6](https://github.com/nijasc/TPM-Scheduler/commit/1dadeb68b410473c1260cb6de0931d0a06b19c29))
* **report:** the public report says over how much flipping its rate was measured ([1dadeb6](https://github.com/nijasc/TPM-Scheduler/commit/1dadeb68b410473c1260cb6de0931d0a06b19c29))

## [2.21.1](https://github.com/nijasc/TPM-Scheduler/compare/v2.21.0...v2.21.1) (2026-12-06)


### Bug Fixes

* **dashboard:** "Flips per day" says how many its tallest bar stands for ([6151d4b](https://github.com/nijasc/TPM-Scheduler/commit/6151d4b9410921180e142c0fbba2397b20595a1d))
* **dashboard:** "per hour" says over how much flipping it was measured ([18bed51](https://github.com/nijasc/TPM-Scheduler/commit/18bed517507dcb9d3e5bf341cec8a4bf2e0ac9df))
* **dashboard:** a card's buttons no longer crush its title and description ([18bed51](https://github.com/nijasc/TPM-Scheduler/commit/18bed517507dcb9d3e5bf341cec8a4bf2e0ac9df))
* **dashboard:** an account's line in the list is shown in full on a phone ([ca27caf](https://github.com/nijasc/TPM-Scheduler/commit/ca27caf1c9d939059930b6951f5571bd92c83430))
* **dashboard:** chart labels are the same size on every screen ([18bed51](https://github.com/nijasc/TPM-Scheduler/commit/18bed517507dcb9d3e5bf341cec8a4bf2e0ac9df))
* **dashboard:** fields with buttons in a form are as wide as fields alone ([6151d4b](https://github.com/nijasc/TPM-Scheduler/commit/6151d4b9410921180e142c0fbba2397b20595a1d))
* **dashboard:** item names in "Recent flips" are readable on a phone ([18bed51](https://github.com/nijasc/TPM-Scheduler/commit/18bed517507dcb9d3e5bf341cec8a4bf2e0ac9df))
* **dashboard:** numbers in neighbouring table columns no longer touch ([18bed51](https://github.com/nijasc/TPM-Scheduler/commit/18bed517507dcb9d3e5bf341cec8a4bf2e0ac9df))
* **dashboard:** on a phone an alert says what it is about before its button ([18bed51](https://github.com/nijasc/TPM-Scheduler/commit/18bed517507dcb9d3e5bf341cec8a4bf2e0ac9df))
* **dashboard:** purse, auctions and total on a phone show their whole line ([18bed51](https://github.com/nijasc/TPM-Scheduler/commit/18bed517507dcb9d3e5bf341cec8a4bf2e0ac9df))
* **dashboard:** selling out shows rows that line up and a count that says what it counts ([6151d4b](https://github.com/nijasc/TPM-Scheduler/commit/6151d4b9410921180e142c0fbba2397b20595a1d))
* **dashboard:** small things that were out of place ([6151d4b](https://github.com/nijasc/TPM-Scheduler/commit/6151d4b9410921180e142c0fbba2397b20595a1d))
* **dashboard:** the chosen settings page is in sight on a phone ([6151d4b](https://github.com/nijasc/TPM-Scheduler/commit/6151d4b9410921180e142c0fbba2397b20595a1d))
* **dashboard:** the console does not open the keyboard on a phone ([6151d4b](https://github.com/nijasc/TPM-Scheduler/commit/6151d4b9410921180e142c0fbba2397b20595a1d))
* **dashboard:** the figures of selling out fit a phone as the Overview's do ([ca27caf](https://github.com/nijasc/TPM-Scheduler/commit/ca27caf1c9d939059930b6951f5571bd92c83430))
* **dashboard:** the game's window in a screenshot is readable on a phone ([6151d4b](https://github.com/nijasc/TPM-Scheduler/commit/6151d4b9410921180e142c0fbba2397b20595a1d))
* **dashboard:** the top bar fits a phone ([18bed51](https://github.com/nijasc/TPM-Scheduler/commit/18bed517507dcb9d3e5bf341cec8a4bf2e0ac9df))

## [2.21.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.20.0...v2.21.0) (2026-12-06)


### Features

* **dashboard:** "Action required" on an account without a booster cookie ([f7b9cfd](https://github.com/nijasc/TPM-Scheduler/commit/f7b9cfd0aa349d497661c986f2e048e2d26b0924))


### Bug Fixes

* a purchase counts towards the worth from the moment it is confirmed ([b1eedd7](https://github.com/nijasc/TPM-Scheduler/commit/b1eedd7a8dbc71596aded35a3105fe2a0a540109))
* **dashboard:** an account's badges go below its name where there is no room ([f27aca6](https://github.com/nijasc/TPM-Scheduler/commit/f27aca6fa86d113b519531a9f8f6cf6875beab44))
* **dashboard:** the alert about a missing booster cookie restarts the bot ([5d474c1](https://github.com/nijasc/TPM-Scheduler/commit/5d474c1159850b541964d452c75d5e716c11b4f3))
* **tpm:** sold auctions that piled up are collected in one go ([ee9b791](https://github.com/nijasc/TPM-Scheduler/commit/ee9b791e256247c9b550b2045f7eab46b32ffc5a))
* **tpm:** the next booster cookie is got in time, not only at a start ([7a9a2ad](https://github.com/nijasc/TPM-Scheduler/commit/7a9a2adbced19f9ffeac6bb1804613aa0253b57c))

## [2.20.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.19.0...v2.20.0) (2026-12-06)


### Features

* **dashboard:** "Sell regularly", per account and for all accounts ([fd19675](https://github.com/nijasc/TPM-Scheduler/commit/fd196750cd107eb1bebb916cf21076f75c5894b5))
* the auction house is kept in order after every start and every quarter of an hour ([a3a7f72](https://github.com/nijasc/TPM-Scheduler/commit/a3a7f72ff444321c3396dbb1851c8451908523e4))
* **tpm:** TPM remembers what it brought into the inventory, and what it cost ([73f1d62](https://github.com/nijasc/TPM-Scheduler/commit/73f1d623f3c1f76222a8796ec82f1c8de8af2120))


### Bug Fixes

* a purchase no longer looks like a loss ([eacfd55](https://github.com/nijasc/TPM-Scheduler/commit/eacfd552e1db0d6a8335d86393426c45c64cce9f))
* **tpm:** bids that piled up are claimed in one go ([4d572dc](https://github.com/nijasc/TPM-Scheduler/commit/4d572dc05d58906cddf46ced07b38ae58d9ed10b))

## [2.19.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.18.2...v2.19.0) (2026-12-06)


### Features

* coins that are bid count towards the worth ([8b9d9bf](https://github.com/nijasc/TPM-Scheduler/commit/8b9d9bf00a7696a88814d411534c41095110d35d))


### Bug Fixes

* **dashboard:** four layouts that did not fit a phone ([d367453](https://github.com/nijasc/TPM-Scheduler/commit/d367453fc396853fa80880479bce572beae7fb20))

## [2.18.2](https://github.com/nijasc/TPM-Scheduler/compare/v2.18.1...v2.18.2) (2026-12-05)


### Bug Fixes

* Coflnet's answers about plans are read the way Coflnet writes them ([6d4f20d](https://github.com/nijasc/TPM-Scheduler/commit/6d4f20d96d81d46a3084c74167c4b3bff2d4ec5f))
* **tpm:** claim buttons are found the way TPM has always found them ([acecaf8](https://github.com/nijasc/TPM-Scheduler/commit/acecaf82eb80bdbed46927677e5aa245ec6a0981))

## [2.18.1](https://github.com/nijasc/TPM-Scheduler/compare/v2.18.0...v2.18.1) (2026-12-05)


### Bug Fixes

* **dashboard:** a hold that is left over can be lifted from the first page ([49ed486](https://github.com/nijasc/TPM-Scheduler/commit/49ed4861ba9f52e80d5e09b73c273621816fe23a))
* **dashboard:** figures that say what they count ([6a50391](https://github.com/nijasc/TPM-Scheduler/commit/6a503914dcfe5a548deb670d5fc2dbaffc742a2b))
* selling out ends even where the bids cannot be read ([2ea5753](https://github.com/nijasc/TPM-Scheduler/commit/2ea5753aa0d20987029d85cc0f9a1f7928ecf96c))

## [2.18.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.17.0...v2.18.0) (2026-12-05)


### Features

* **dashboard:** a Liquidate page to sell out ([4eb1f41](https://github.com/nijasc/TPM-Scheduler/commit/4eb1f418362acff128e2dbf71df1c0ae39425dbb))
* **dashboard:** collect sold auctions from the Items tab ([f71999c](https://github.com/nijasc/TPM-Scheduler/commit/f71999cf8db0802ae3e3a38f283b6d0a884c7daf))
* selling out, account by account, until all is sold or an amount is reached ([ae0e83d](https://github.com/nijasc/TPM-Scheduler/commit/ae0e83dad9bf9f1fa0ee199f86e25bda21dee989))
* the scheduler reads TPM's hold and what an account bid on ([6c0dd77](https://github.com/nijasc/TPM-Scheduler/commit/6c0dd778c92e5f71c0c669ba0433875cfeb73e58))
* **tpm:** a hold on which the bot buys nothing ([1dffb36](https://github.com/nijasc/TPM-Scheduler/commit/1dffb36b05d3d84dd826307e2e7ec5058623c4da))
* **tpm:** bids are read and claimed, and sold auctions collected ([f43e31e](https://github.com/nijasc/TPM-Scheduler/commit/f43e31e7d148140a8cf0a0c4398472b8f81e6a52))

## [2.17.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.16.0...v2.17.0) (2026-12-04)


### Features

* a public report at /public, without names and without login ([2fd81b1](https://github.com/nijasc/TPM-Scheduler/commit/2fd81b1eca0aa6a05cb5eca6a7d8993a894fddf4))
* **dashboard:** the public report is switched on in the settings ([bfac208](https://github.com/nijasc/TPM-Scheduler/commit/bfac208a138d348513e4a53cb0afb97d9fc06ad9))


### Bug Fixes

* Coflnet is asked without a name in front where TPM runs one account ([c34bd56](https://github.com/nijasc/TPM-Scheduler/commit/c34bd56add3a2c2a095b57e06d68c7315c026976))

## [2.16.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.15.0...v2.16.0) (2026-12-04)


### Features

* Coflnet's plans can be read and moved between accounts through the bot ([827ca8a](https://github.com/nijasc/TPM-Scheduler/commit/827ca8a602eba2be5c4fe701b5084f2d8ea4e138))
* **dashboard:** Coflnet's plans, account by account ([0f4a1dd](https://github.com/nijasc/TPM-Scheduler/commit/0f4a1dd6bd4ecc541a8c18e4b7b408579b7ae4b1))
* **tpm:** TPM notes the account's Hypixel rank ([270cc30](https://github.com/nijasc/TPM-Scheduler/commit/270cc30c53c6531b3f05aeab8b5b99b9e04c10c0))

## [2.15.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.14.0...v2.15.0) (2026-12-04)


### Features

* a Coflnet sign-in is picked up and the account verified by itself ([f518fa2](https://github.com/nijasc/TPM-Scheduler/commit/f518fa29f4f90574df3cc45c655de2049c53faf1))
* **dashboard:** the bot notices a Coflnet sign-in within seconds ([07feab2](https://github.com/nijasc/TPM-Scheduler/commit/07feab21a23c52a0576818f06124bdb245469cab))

## [2.14.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.13.0...v2.14.0) (2026-12-04)


### Features

* a library of pictures of what the bot sees ([0cb122d](https://github.com/nijasc/TPM-Scheduler/commit/0cb122de8a18766ee4fc0c87c24c49812b5a335f))
* **dashboard:** a Screenshots page ([2445463](https://github.com/nijasc/TPM-Scheduler/commit/24454631444b248855802252392a68d3566f452c))
* **tpm:** what is on the bot's screen is written down ([3baf22f](https://github.com/nijasc/TPM-Scheduler/commit/3baf22f36426dd3160eae4e35aedb1c1be5b9a61))


### Bug Fixes

* **dashboard:** the labels of a chart's axis are no longer cut off ([fa7a5eb](https://github.com/nijasc/TPM-Scheduler/commit/fa7a5ebf4312f9fb7ae173bc3bce3f277fd7e899))
* the worth is only written down once purse and auction house are read ([85e09c2](https://github.com/nijasc/TPM-Scheduler/commit/85e09c2e437a160b75fda2b521fc3f3e6e2f2898))

## [2.13.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.12.0...v2.13.0) (2026-12-04)


### Features

* **cli:** accounts on the command line ([9ad4dd0](https://github.com/nijasc/TPM-Scheduler/commit/9ad4dd0c5f99622bdcbe81a98f67fb2e85b638fb))
* **dashboard:** flipping time, profit and profit per hour on the Overview ([23b08fb](https://github.com/nijasc/TPM-Scheduler/commit/23b08fbb9a29a0cebcb8d3e4157ef419cfc5f5e6))
* the time an account really flipped is counted, to the second ([44ff246](https://github.com/nijasc/TPM-Scheduler/commit/44ff246fa2f4f1cbf60f59f417a6f39921d33ffb))
* **tpm:** TPM says the moment it starts and stops being able to flip ([3bd35f7](https://github.com/nijasc/TPM-Scheduler/commit/3bd35f7ad1fd860f405fde957463da9180e4b5f1))

## [2.12.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.11.0...v2.12.0) (2026-12-04)


### Features

* **dashboard:** several accounts, each with its skin, and all of them together ([ee24c44](https://github.com/nijasc/TPM-Scheduler/commit/ee24c44b909b7e0e3b45a1809655ab8674ca877a))


### Bug Fixes

* **tpm:** two TPMs starting in one folder no longer trip over the logs folder ([f183184](https://github.com/nijasc/TPM-Scheduler/commit/f1831844032b6abc1cd0e171b0467c3880fe635a))

## [2.11.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.10.2...v2.11.0) (2026-12-04)


### Features

* **accounts:** a bot folder of its own for every further account ([7f34677](https://github.com/nijasc/TPM-Scheduler/commit/7f34677b4a2621c178afb769fd5ade524c27a70f))
* **accounts:** the scheduler runs one TPM per account, side by side ([70778c8](https://github.com/nijasc/TPM-Scheduler/commit/70778c85715f2581f86732ef32f29ff7030ce388))

## [2.10.2](https://github.com/nijasc/TPM-Scheduler/compare/v2.10.1...v2.10.2) (2026-12-04)


### Bug Fixes

* **tpm:** join Hypixel as Minecraft 26.3 ([06d510e](https://github.com/nijasc/TPM-Scheduler/commit/06d510ec3d6f656cb8447c110f30f07f20d51f71))

## [2.10.1](https://github.com/nijasc/TPM-Scheduler/compare/v2.10.0...v2.10.1) (2026-12-04)


### Bug Fixes

* **dashboard:** an update reaches the browser at once, whatever caches sit in between ([b2a0618](https://github.com/nijasc/TPM-Scheduler/commit/b2a06187073fa3e423427a62de03879441b5000f))

## [2.10.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.9.0...v2.10.0) (2026-12-04)


### Features

* **dashboard:** worth over time with the purse and the auction items as lines to switch on ([23ea604](https://github.com/nijasc/TPM-Scheduler/commit/23ea6044899ba472b32afd825489c7e6e4c59c37))


### Bug Fixes

* **tpm:** build TPM again (one wrong figure in a check of the price cuts) ([389fca1](https://github.com/nijasc/TPM-Scheduler/commit/389fca10324a979464e92372adbc71ea42ec05f8))

## [2.9.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.8.0...v2.9.0) (2026-12-04)


### Features

* **dashboard:** a much leaner dashboard ([c449f07](https://github.com/nijasc/TPM-Scheduler/commit/c449f071b0b94d145d46bc5e78b7ce24af60bbdb))
* **dashboard:** made for phones, and installable as an app ([c449f07](https://github.com/nijasc/TPM-Scheduler/commit/c449f071b0b94d145d46bc5e78b7ce24af60bbdb))

## [2.8.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.7.1...v2.8.0) (2026-12-04)


### Features

* **dashboard:** what each auction cost, and a Cut button next to it ([29dcee9](https://github.com/nijasc/TPM-Scheduler/commit/29dcee9f48a2ff7f3bc3c175ccc70c5d4b4d6b2b))
* price cuts for auctions that do not sell ([29dcee9](https://github.com/nijasc/TPM-Scheduler/commit/29dcee9f48a2ff7f3bc3c175ccc70c5d4b4d6b2b))
* **tpm:** cut prices on a schedule (off until set) ([29dcee9](https://github.com/nijasc/TPM-Scheduler/commit/29dcee9f48a2ff7f3bc3c175ccc70c5d4b4d6b2b))


### Bug Fixes

* **dashboard:** the inventory is not part of total worth ([29dcee9](https://github.com/nijasc/TPM-Scheduler/commit/29dcee9f48a2ff7f3bc3c175ccc70c5d4b4d6b2b))

## [2.7.1](https://github.com/nijasc/TPM-Scheduler/compare/v2.7.0...v2.7.1) (2026-12-04)


### Bug Fixes

* **dashboard:** release notes always show something ([cc2fc4f](https://github.com/nijasc/TPM-Scheduler/commit/cc2fc4f5d1c2298c2acfe155c53062625444dee2))

## [2.7.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.6.0...v2.7.0) (2026-12-04)


### Features

* **dashboard:** the Overview shows only what matters, and always the inventory ([c516d21](https://github.com/nijasc/TPM-Scheduler/commit/c516d2163b51c0eb827beb177d4035052ee9f37e))
* **dashboard:** update everything with one button ([c516d21](https://github.com/nijasc/TPM-Scheduler/commit/c516d2163b51c0eb827beb177d4035052ee9f37e))
* **tpm:** record Hypixel's menus, and check TPM's readers against the recordings ([d9b2545](https://github.com/nijasc/TPM-Scheduler/commit/d9b2545198ee469c1c492bda9f34082c45628774))


### Bug Fixes

* **tpm:** a menu that was opened to look at it is never bought from ([d9b2545](https://github.com/nijasc/TPM-Scheduler/commit/d9b2545198ee469c1c492bda9f34082c45628774))

## [2.6.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.5.0...v2.6.0) (2026-12-04)


### Features

* **dashboard:** Profit card, and real profit in recent flips and the daily chart ([2dae592](https://github.com/nijasc/TPM-Scheduler/commit/2dae5924a720a61ab635173fea61418d0df0d3b7))
* **tpm:** a ledger of what each listed item cost ([2dae592](https://github.com/nijasc/TPM-Scheduler/commit/2dae5924a720a61ab635173fea61418d0df0d3b7))
* what a flip really earned ([2dae592](https://github.com/nijasc/TPM-Scheduler/commit/2dae5924a720a61ab635173fea61418d0df0d3b7))

## [2.5.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.4.0...v2.5.0) (2026-12-04)


### Features

* **dashboard:** worth over time ([41c32d5](https://github.com/nijasc/TPM-Scheduler/commit/41c32d5e38e37908d4e649ee03e48211bcbfd4ce))
* one command that updates everything and keeps the bot folder as it is ([4d49dcd](https://github.com/nijasc/TPM-Scheduler/commit/4d49dcddef1fc24051f8b91431e4ba8740e78659))


### Bug Fixes

* a new nijasc-tpm is noticed within half an hour, and at once when TPM is newer ([41c32d5](https://github.com/nijasc/TPM-Scheduler/commit/41c32d5e38e37908d4e649ee03e48211bcbfd4ce))

## [2.4.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.3.1...v2.4.0) (2026-12-04)


### Features

* **dashboard:** Items tab with the inventory, the auctions and buttons to sell and relist ([2d62faf](https://github.com/nijasc/TPM-Scheduler/commit/2d62faffeea5017c6dba545926209b9a14e660f8))
* **dashboard:** purse, auctions, inventory and total worth on the Overview ([2d62faf](https://github.com/nijasc/TPM-Scheduler/commit/2d62faffeea5017c6dba545926209b9a14e660f8))
* **dashboard:** recent flips show the item's picture, target price and profit, and link to Coflnet ([2d62faf](https://github.com/nijasc/TPM-Scheduler/commit/2d62faffeea5017c6dba545926209b9a14e660f8))
* **dashboard:** the flip settings Coflnet uses ([2d62faf](https://github.com/nijasc/TPM-Scheduler/commit/2d62faffeea5017c6dba545926209b9a14e660f8))
* **dashboard:** the version in the header ([2d62faf](https://github.com/nijasc/TPM-Scheduler/commit/2d62faffeea5017c6dba545926209b9a14e660f8))
* **tpm:** pets get their own picture on the dashboard ([2d62faf](https://github.com/nijasc/TPM-Scheduler/commit/2d62faffeea5017c6dba545926209b9a14e660f8))


### Bug Fixes

* a release without the TPM program is skipped instead of falling back to the original TPM ([2d62faf](https://github.com/nijasc/TPM-Scheduler/commit/2d62faffeea5017c6dba545926209b9a14e660f8))

## [2.3.1](https://github.com/nijasc/TPM-Scheduler/compare/v2.3.0...v2.3.1) (2026-12-04)


### Bug Fixes

* **tpm:** the answer to a dashboard request is written down in every case ([e9d2299](https://github.com/nijasc/TPM-Scheduler/commit/e9d2299509ae2b0b69d7212e283a2c2ca92130a9))

## [2.3.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.2.1...v2.3.0) (2026-12-04)


### Features

* **tpm:** a bot that is stuck in one state frees itself after two minutes ([e123ce9](https://github.com/nijasc/TPM-Scheduler/commit/e123ce999122e71a90e47114280a0ce21320c866))
* **tpm:** an account can always be named in full on the console ([e123ce9](https://github.com/nijasc/TPM-Scheduler/commit/e123ce999122e71a90e47114280a0ce21320c866))
* **tpm:** place the bid Coflnet asks for to verify an account ([0acbe96](https://github.com/nijasc/TPM-Scheduler/commit/0acbe963eaf9ad569e8c4a2fdb94c68366dce094))
* **tpm:** sell the inventory and relist expired auctions on request ([e123ce9](https://github.com/nijasc/TPM-Scheduler/commit/e123ce999122e71a90e47114280a0ce21320c866))
* **tpm:** write down purse, inventory, auctions and Coflnet's settings for the dashboard ([e123ce9](https://github.com/nijasc/TPM-Scheduler/commit/e123ce999122e71a90e47114280a0ce21320c866))


### Bug Fixes

* **tpm:** claim sold auctions on Minecraft 26.1 ([0acbe96](https://github.com/nijasc/TPM-Scheduler/commit/0acbe963eaf9ad569e8c4a2fdb94c68366dce094))
* **tpm:** price lookups at Coflnet send the item in the shape Coflnet reads ([0acbe96](https://github.com/nijasc/TPM-Scheduler/commit/0acbe963eaf9ad569e8c4a2fdb94c68366dce094))
* **tpm:** relisting no longer switches itself off right after joining SkyBlock ([0acbe96](https://github.com/nijasc/TPM-Scheduler/commit/0acbe963eaf9ad569e8c4a2fdb94c68366dce094))

## [2.2.1](https://github.com/nijasc/TPM-Scheduler/compare/v2.2.0...v2.2.1) (2026-12-04)


### Bug Fixes

* **tpm:** build TPM when there is no lock file ([ebc96b3](https://github.com/nijasc/TPM-Scheduler/commit/ebc96b3ec9f8f598e343283003d09d048e554589))

## [2.2.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.1.0...v2.2.0) (2026-12-04)


### Features

* **tpm:** join Hypixel as Minecraft 26.1 ([dd01d1b](https://github.com/nijasc/TPM-Scheduler/commit/dd01d1b03a544f36f7a96eaf71f2de8c2a17fa34))


### Bug Fixes

* **tpm:** colours given as #rrggbb no longer leave digits in names and prices ([5139e05](https://github.com/nijasc/TPM-Scheduler/commit/5139e05bb4478657d98075bbe794ee74edbd890f))

## [2.1.0](https://github.com/nijasc/TPM-Scheduler/compare/v2.0.0...v2.1.0) (2026-12-04)


### Features

* **dashboard:** choose the Cloudflare Tunnel in the browser ([50ed9d7](https://github.com/nijasc/TPM-Scheduler/commit/50ed9d7eb6b5a32a2241669dc83f042559b55e45))
* **dashboard:** Network tab with graphs and the bottleneck ([9efb37e](https://github.com/nijasc/TPM-Scheduler/commit/9efb37ee967a1f55ce0721d536ecc6e712c55226))
* **dashboard:** sign in to Coflnet from the dashboard ([50ed9d7](https://github.com/nijasc/TPM-Scheduler/commit/50ed9d7eb6b5a32a2241669dc83f042559b55e45))
* **dashboard:** step-by-step first-time setup ([50ed9d7](https://github.com/nijasc/TPM-Scheduler/commit/50ed9d7eb6b5a32a2241669dc83f042559b55e45))
* download TPM from this repository's releases ([8e741f8](https://github.com/nijasc/TPM-Scheduler/commit/8e741f81a8d8d72856dba3ed517f0f45dc4f7d8d))
* measure the speed of the connection, Hypixel, this machine and Coflnet ([30bbad9](https://github.com/nijasc/TPM-Scheduler/commit/30bbad9429520fd0c5303de76395d4558858f754))
* stop TPM when Hypixel requires a newer Minecraft version ([50ed9d7](https://github.com/nijasc/TPM-Scheduler/commit/50ed9d7eb6b5a32a2241669dc83f042559b55e45))
* **tpm:** report the server's TPS and TPM's timer lag ([60f7efc](https://github.com/nijasc/TPM-Scheduler/commit/60f7efc23814bed60819c7f508d698bfec6f7bec))
* update nijasc-tpm from the dashboard, with a changelog ([50ed9d7](https://github.com/nijasc/TPM-Scheduler/commit/50ed9d7eb6b5a32a2241669dc83f042559b55e45))


### Bug Fixes

* **dashboard:** empty places no longer show the word "null" ([50ed9d7](https://github.com/nijasc/TPM-Scheduler/commit/50ed9d7eb6b5a32a2241669dc83f042559b55e45))
* **installer:** a failed install leaves no half-unpacked copy behind ([50ed9d7](https://github.com/nijasc/TPM-Scheduler/commit/50ed9d7eb6b5a32a2241669dc83f042559b55e45))
* **tpm:** connect to a remote backend only when one is configured ([46bdd91](https://github.com/nijasc/TPM-Scheduler/commit/46bdd91a55ac20a7b1fcf0daae104311aa17b474))
