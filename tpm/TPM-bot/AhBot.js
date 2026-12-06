const { makeBot } = require("./bot.js");
const { getPackets } = require("./packets.js");
const { debug, logmc } = require("../logger.js");
const { config } = require('../config.js');
const { getStats, getPingStats, sendDiscord, formatNumber } = require('./Utils.js');
const CoflWs = require("./CoflWs.js");
const StateManager = require("./StateManager.js");
const AutoIsland = require('./AutoIsland.js');
const MessageHandler = require('./MessageHandler.js');
const AutoBuy = require('./AutoBuy.js');
const RelistHandler = require('./RelistHandler.js');
const BankHandler = require("./BankHandler.js");
const { startTelemetry, trackFlipping } = require('./Telemetry.js');
const { CoflVerifier } = require('./Verify.js');
const { readHold } = require('./Hold.js');
const { Panel } = require('./Panel.js');
const { Ledger } = require('./Ledger.js');
const { reasonText } = require('./Compat.js');
const { webhookFormat, useItemImage } = config;


class AhBot {

    constructor(ign, TPMSocket, destroyBot, safeIgn) {
        this.ign = ign;
        this.bot = null;
        this.autoBuy = null;
        this.webhook = null;
        this.ws = null;
        this.coflSocket = null;
        this.island = null;
        this.state = null;
        this.packets = null;
        this.relist = null;
        this.bank = null;
        this.sold = 0;
        this.bought = [];
        this.tpm = TPMSocket;
        this.start = Date.now();
        this.destroyBot = destroyBot;
        this.safeIgn = safeIgn;
        this.panel = null;
        this.ledger = null;
        this.verifier = null;

        this.updateBought = this.updateBought.bind(this);
        this.updateSold = this.updateSold.bind(this);//this whole binding thing is getting annoying
    }

    async startBot() {
        const { bot, safeIgn: ign, tpm } = this //screw "this"

        startTelemetry(bot, ign);//nijasc-tpm: server TPS and timer lag for the dashboard

        let packets = getPackets(ign);

        const state = new StateManager(bot);
        state.saveQueue()//This just makes the file if it doesn't exist
        //nijasc-tpm: on hold the bot buys nothing (see Hold.js). Read before anything can buy.
        state.hold = readHold(bot.username || ign);
        if (state.hold) logmc(`§6[§bTPM§6] §e${bot.username || ign} is on hold: it sells and collects, and buys nothing.`);

        const coflSocket = new CoflWs(ign, bot);
        const ws = coflSocket.getWs();

        try {//nijasc-tpm: says the moment the bot starts and stops being able to flip, for the time flipped
            trackFlipping(bot, ign, state, coflSocket);
        } catch (e) {
            debug(`Could not start timing the flipping: ${e}`);
        }

        const relist = new RelistHandler(bot, state, tpm, this.updateSold, coflSocket);

        const island = new AutoIsland(ign, state, bot);

        const webhook = new MessageHandler(ign, bot, coflSocket, state, relist, island, this.updateSold, this.updateBought, tpm);

        const bank = new BankHandler(bot, state);

        const autoBuy = new AutoBuy(bot, webhook, coflSocket, ign, state, relist, bank);

        try {//nijasc-tpm: what each listed item cost, so that a sale can say what it really earned
            this.ledger = new Ledger(bot.username || ign);
            relist.ledger = this.ledger;
            webhook.ledger = this.ledger;
            relist.purchaseInfo = (auctionID) => webhook.getObjects().relist[auctionID] || null;
            relist.onLateSale = (name, price, itemUuid) => webhook.reportSale('collected', name, price, '', null, itemUuid);
        } catch (e) {
            debug(`Could not start the ledger: ${e}`);
        }

        try {//nijasc-tpm: purse, inventory and auctions for the dashboard, and its buttons (/nt)
            this.panel = new Panel(bot, bot.username || ign, state, relist, coflSocket, island);
            this.panel.ledger = this.ledger;
            relist.panel = this.panel;
            webhook.panel = this.panel;
        } catch (e) {
            debug(`Could not start the dashboard data: ${e}`);
        }

        try {//nijasc-tpm: answers Coflnet's "verify by bidding <n>" by itself
            this.verifier = new CoflVerifier(bot, state, island, coflSocket);
        } catch (e) {
            debug(`Could not start the Coflnet verifier: ${e}`);
        }

        this.autoBuy = autoBuy;
        this.webhook = webhook;
        this.ws = ws;
        this.relist = relist;
        this.coflSocket = coflSocket;
        this.island = island;
        this.state = state;
        this.bank = bank;
        this.packets = packets;

        bot.on('kicked', (reason) => {
            coflSocket.closeSocket();
            state.set(null);
            reason = reasonText(reason);
            logmc(`§6[§bTPM§6] §c${ign} kicked because ${reason} :(`);
            sendDiscord({
                title: 'Bot kicked!',
                color: 12058678,
                fields: [
                    {
                        name: '',
                        value: `${ign} kicked because \`${reason}\``,
                    }
                ],
                thumbnail: {
                    url: this.bot.head,
                },
                footer: {
                    text: `TPM Rewrite`,
                    icon_url: 'https://media.discordapp.net/attachments/1303439738283495546/1304912521609871413/3c8b469c8faa328a9118bddddc6164a3.png?ex=67311dfd&is=672fcc7d&hm=8a14479f3801591c5a26dce82dd081bd3a0e5c8f90ed7e43d9140006ff0cb6ab&=&format=webp&quality=lossless&width=888&height=888',
                }
            }, bot.head, true)
            this.destroyBot(ign, true);
        })

    }

    async createBot() {
        return new Promise(async (resolve) => {
            this.bot = await makeBot(this.ign, this.safeIgn);
            this.startBot();
            resolve();
        })
    }

    async stop() {
        this.state.queueAdd('rip', "death", 3);//let everything clear out first
    }

    handleTerminal(command, message) {
        switch (command) {
            case 'chat':
                this.packets?.sendMessage(message);
                break;
            case '/cofl':
            case "/tpm":
            case '/icymacro':
                this.coflSocket.handleCommand(`/cofl ${message}`);
                break;
            case "/fc":
                this.coflSocket.handleCommand(`/cofl chat ${message}`);
                break;
            case "/stats":
                getStats(this.bot, this.coflSocket.handleCommand, this.ws, this.sold, this.bought, this.start);
                break;
            case "/ping":
                getPingStats(this.bot, this.coflSocket.handleCommand, this.ws, this.sold, this.bought);
                break;
            case "/test":
                sendDiscord({
                    title: 'LEGENDARY FLIP WOOOOO!!!',
                    color: 16629250,
                    fields: [
                        {
                            name: '',
                            value: this.webhook.formatString(webhookFormat, 'Hyperion', '1.7B', '100,000', '1.7B', '50', "NUGGET", "Craft Cost", "000000000000000000", "100K", this.bot.username, "24", "100m"),
                        }
                    ],
                    thumbnail: {
                        url: useItemImage ? `https://sky.coflnet.com/static/icon/HYPERION` : this.bot.head,
                    },
                    footer: {
                        text: `TPM Rewrite - Found by Craft Cost - Purse ${formatNumber(this.bot.getPurse(true))}`,
                        icon_url: 'https://media.discordapp.net/attachments/1303439738283495546/1304912521609871413/3c8b469c8faa328a9118bddddc6164a3.png?ex=67311dfd&is=672fcc7d&hm=8a14479f3801591c5a26dce82dd081bd3a0e5c8f90ed7e43d9140006ff0cb6ab&=&format=webp&quality=lossless&width=888&height=888',
                    }
                }, this.bot.head, true, this.bot.username)
                sendDiscord({
                    title: 'Item purchased',
                    color: 2615974,
                    fields: [
                        {
                            name: '',
                            value: this.webhook.formatString(webhookFormat, 'Hyperion', '1.7B', '100,000', '1.7B', '50', "NUGGET", "Craft Cost", "000000000000000000", "100K", this.bot.username),
                        }
                    ],
                    thumbnail: {
                        url: useItemImage ? `https://sky.coflnet.com/static/icon/HYPERION` : this.bot.head,
                    },
                    footer: {
                        text: `TPM Rewrite - Found by Craft Cost - Purse ${formatNumber(this.bot.getPurse(true))}`,
                        icon_url: 'https://media.discordapp.net/attachments/1303439738283495546/1304912521609871413/3c8b469c8faa328a9118bddddc6164a3.png?ex=67311dfd&is=672fcc7d&hm=8a14479f3801591c5a26dce82dd081bd3a0e5c8f90ed7e43d9140006ff0cb6ab&=&format=webp&quality=lossless&width=888&height=888',
                    }
                }, this.bot.head, false, this.bot.username)
                break;
            case "checkBids": {
                this.relist.checkBids();
                break;
            }
            case "/nt"://nijasc-tpm: what the dashboard's buttons send
                if (this.panel) this.panel.command(message);
                break;
        }
    }

    initAskPrefix(igns, sub = 3) {
        //nijasc-tpm: an account can be given as a login token instead of a name: that never goes into the log
        debug(Array.isArray(igns) ? igns.map((ign) => (String(ign).length > 16 ? '(token login)' : ign)) : '');
        let thisPrefix = this.ign.substring(0, sub);
        debug(`|${thisPrefix}|`)
        if (sub > 10) return this.safeIgn;//recursive safety
        try {
            igns.forEach(ign => {
                if (ign.substring(0, sub) == thisPrefix && ign !== this.ign) {
                    debug(`${ign} start was the same as ${thisPrefix}.`)
                    sex//i forgot how to throw errors and this is faster than looking it up
                }
            })
        } catch (e) {
            debug(`retrying, ${e}`)
            return this.initAskPrefix(igns, ++sub);
        }

        return thisPrefix;
    }

    getBot() {
        return this.bot;
    }

    updateSold() {
        this.sold++;
    }

    updateBought(profit) {
        this.bought.push(profit);
    }
}

module.exports = AhBot;
