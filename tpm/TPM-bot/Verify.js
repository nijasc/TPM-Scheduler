const axios = require('axios');
const { logmc, debug, error } = require('../logger.js');
const { config } = require('../config.js');
const { sleep, betterOnce, getWindowName, getSlotLore, noColorCodes } = require('./Utils.js');
const { nbtOf, itemKind, describeWindow, isChat } = require('./Compat.js');

// nijasc-tpm: Coflnet only gives full-speed flips to an account it has verified. It asks:
//
//     Please verify that you are indeed <name> by bidding 868 on a random auction.
//
// and tries a shortcut of its own that often is "already in use". This does what the
// message asks: it bids exactly that many coins on an auction, once, and nothing else.
//
// What keeps it safe:
//   - the amount is the number Coflnet named, never more, and never above MAX_BID;
//   - only an auction (not buy-it-now) without bids that starts at or below the amount
//     is chosen, so the amount is a valid bid as it is;
//   - before the bid is submitted the menu has to show exactly that amount, and before
//     it is confirmed the confirmation has to name exactly that amount; anything else
//     closes the menu and writes down what the menu looked like;
//   - it only starts while the bot is idle on its island, gives the bot back within
//     STEP_LIMIT, and tries a given number at most MAX_TRIES times;
//   - "autoVerify": false in config.json5 switches it off.

// Coflnet's own sentence, from its start. The words alone could be written by anybody in
// Coflnet's chat, which arrives over the same connection, and every bot that reads it would
// go and bid.
const REQUEST = /^\[Coflnet\]:\s+You connected from an unknown account\. Please verify that you are indeed (\w{1,16}) by bidding (\d{1,6}) on a random auction/;
const VERIFIED = /(successfully verified|is now verified|are now verified|verification (was )?successful)/i;
const AUCTIONS = 'https://api.hypixel.net/v2/skyblock/auctions';
const MAX_BID = 9999;           // coins; Coflnet asks for three digits
const MAX_PAGES = 25;
const MAX_TRIES = 3;
const STEP_LIMIT = 25000;       // ms for one attempt in the menus
const MIN_TIME_LEFT = 10 * 60 * 1000;

/* An auction `amount` coins can be bid on as they are: a real auction, nobody bid yet, it
   starts at or below the amount, it runs for a while longer and it is not our own. */
function pickAuction(auctions, amount, ownUuid, now = Date.now()) {
    if (!Array.isArray(auctions)) return null;
    const fits = auctions.filter((auction) => auction && typeof auction === 'object'
        && !auction.bin && !auction.claimed
        && typeof auction.uuid === 'string' && /^[0-9a-f]{32}$/.test(auction.uuid)
        && Number(auction.highest_bid_amount || 0) === 0
        && (!Array.isArray(auction.bids) || auction.bids.length === 0)
        && Number(auction.starting_bid) > 0 && Number(auction.starting_bid) <= amount
        && Number(auction.end) - now > MIN_TIME_LEFT
        && auction.auctioneer !== ownUuid);
    if (!fits.length) return null;
    fits.sort((a, b) => Number(b.end) - Number(a.end));     // the one that stays longest
    return fits[0];
}

/* Every "<number> coins" in a text, as numbers. */
function coinAmounts(text) {
    const found = [];
    const pattern = /(\d[\d,]*) coins?\b/g;
    const clean = noColorCodes(String(text || '')) || '';
    let match;
    while ((match = pattern.exec(clean)) !== null) {
        const value = parseInt(match[1].replace(/,/g, ''), 10);
        if (Number.isFinite(value)) found.push(value);
    }
    return found;
}

function itemTitle(item) {
    const tag = nbtOf(item);
    return (tag && tag.value.display.value.Name && tag.value.display.value.Name.value) || '';
}

function itemText(item) {
    const lore = getSlotLore(item) || [];
    return [itemTitle(item)].concat(lore).join('\n');
}

async function fetchPage(page) {
    const response = await axios.get(AUCTIONS, { params: { page: page }, timeout: 15000 });
    return response.data;
}

/* What a slot says, short enough for one line of the console. */
function slotSays(window, slot) {
    try {
        const item = window && window.slots ? window.slots[slot] : null;
        if (!item) return `slot ${slot} is empty`;
        const text = (noColorCodes(itemText(item)) || '').replace(/\s*\n\s*/g, ' / ').trim();
        return `slot ${slot} is ${item.name} "${text.slice(0, 160)}"`;
    } catch (e) {
        return `slot ${slot} could not be read`;
    }
}

class Unexpected extends Error { }

class CoflVerifier {

    constructor(bot, state, island, coflSocket, options = {}) {
        this.bot = bot;
        this.state = state;
        this.island = island;
        this.enabled = config.autoVerify !== false;
        this.fetchPage = options.fetchPage || fetchPage;
        this.pause = options.pause || sleep;
        this.gap = options.gap === undefined ? 60000 : options.gap;      // ms between attempts
        this.code = null;
        this.tries = 0;
        this.busy = false;
        this.gaveUp = false;
        this.lastTry = 0;
        this.done = new Set();
        this.onMessage = this.onMessage.bind(this);
        try {
            coflSocket.getWs().on('messageText', this.onMessage);
        } catch (e) {
            debug(`Could not listen for Coflnet's verification request: ${e}`);
        }
        this.timer = setInterval(() => { this.tick(); }, options.every || 5000);
        try {
            bot.once('end', () => clearInterval(this.timer));
        } catch (e) {
            clearInterval(this.timer);
        }
    }

    stop() {
        clearInterval(this.timer);
    }

    /* Coflnet said something. */
    onMessage(text) {
        try {
            const clean = (noColorCodes(String(text || '')) || '').trim();
            if (clean.includes('[Chat]')) return;       // what another Coflnet user wrote: not Coflnet asking
            const match = clean.match(REQUEST);
            if (match) {
                const code = parseInt(match[2], 10);
                if (!(code > 0 && code <= MAX_BID)) return;
                // ... and it is this account Coflnet asks about
                const own = String((this.bot && this.bot.username) || '');
                if (own && match[1].toLowerCase() !== own.toLowerCase()) return;
                if (code !== this.code) {
                    this.code = code;
                    this.tries = 0;
                    this.gaveUp = false;
                }
            } else if (VERIFIED.test(clean) && !/not verified|haven't verified/i.test(clean)) {
                this.code = null;
            }
        } catch (e) {
            debug(`Could not read a Coflnet message: ${e}`);
        }
    }

    ready() {
        return this.state.get() === null && !this.bot.currentWindow && this.island.onIslandCheck();
    }

    tick() {
        if (!this.enabled || this.busy || this.code === null || this.done.has(this.code)) return;
        if (this.tries >= MAX_TRIES) {
            if (!this.gaveUp) {
                this.gaveUp = true;
                logmc(`§6[§bTPM§6] §cCould not do Coflnet's check by itself. To do it by hand: bid ${this.code} coins on any auction.`);
            }
            return;
        }
        if (Date.now() - this.lastTry < this.gap || !this.ready()) return;
        this.attempt().catch((e) => error(`Coflnet check failed`, e));
    }

    async attempt() {
        const code = this.code;
        this.busy = true;
        this.tries++;
        this.lastTry = Date.now();
        let ours = false;       // true while the bot's state is ours to give back
        try {
            const auction = await this.findAuction(code);
            if (!auction) {
                logmc(`§6[§bTPM§6] §8Found no auction to bid ${code} coins on for Coflnet's check. Trying again later.`);
                return false;
            }
            if (!this.ready()) {        // a flip came in while the list was loading: it goes first
                this.tries--;
                return false;
            }
            this.state.set('verifying');
            this.state.setAction();
            ours = true;
            logmc(`§6[§bTPM§6] §8Bidding ${code} coins on an auction for Coflnet's check`);
            const placed = await this.bid(auction, code);
            if (placed) {
                this.done.add(code);
                logmc(`§6[§bTPM§6] §aBid ${code} coins for Coflnet's check. Coflnet needs up to a minute to notice.`);
            } else {
                logmc(`§6[§bTPM§6] §8Sent the bid of ${code} coins for Coflnet's check, but saw no confirmation.`);
            }
            return placed;
        } catch (e) {
            if (e instanceof Unexpected) logmc(`§6[§bTPM§6] §cCoflnet's check was not done: ${e.message}`);
            else logmc(`§6[§bTPM§6] §cCoflnet's check was not done: ${e && e.message ? e.message : e}`);
            return false;
        } finally {
            if (ours) {
                try { this.bot.betterWindowClose(); } catch (e) { /* nothing open */ }
                if (this.state.get() === 'verifying') this.state.set(null);
                this.state.setAction();
            }
            this.busy = false;
        }
    }

    async findAuction(code) {
        const own = String(this.bot.uuid || '').replace(/-/g, '');
        for (let page = 0; page < MAX_PAGES; page++) {
            let data;
            try {
                data = await this.fetchPage(page);
            } catch (e) {
                debug(`Could not load the auction list: ${e}`);
                return null;
            }
            const found = pickAuction(data && data.auctions, code, own);
            if (found) return found;
            if (!data || !(page + 1 < Number(data.totalPages))) break;
        }
        return null;
    }

    async openWindow(title) {
        await betterOnce(this.bot, 'windowOpen', null, 5000);
        const name = getWindowName(this.bot.currentWindow);
        if (name !== title) throw new Unexpected(`"${name}" opened instead of "${title}"`);
        await this.pause(400);      // let the menu fill
        return this.bot.currentWindow;
    }

    /* Returns true when the server confirmed the bid, false when it stayed silent. Throws
       (and has changed nothing) when a menu is not what it must be. */
    async bid(auction, code) {
        const { bot } = this;
        const until = Date.now() + STEP_LIMIT;
        const check = () => {
            if (Date.now() > until) throw new Unexpected('it took too long');
            if (this.state.get() !== 'verifying') throw new Unexpected('the auction did not take the bid');
            if (!bot.currentWindow) throw new Unexpected('the menu closed');
        };
        let said = [];
        const listen = (message, type) => {
            try { if (isChat(type)) said.push(message.getText(null)); } catch (e) { /* not text */ }
        };
        bot.on('message', listen);
        try {
            bot.chat(`/viewauction ${auction.uuid}`);
            let window = await this.openWindow('Auction View');
            check();

            // 31 is the amount, 29 submits it
            let shown = coinAmounts(itemTitle(window.slots[31]));
            if (shown.length !== 1) throw new Unexpected(`no bid amount where it should be (${slotSays(window, 31)}). Menu: ${describeWindow(window)}`);
            if (shown[0] > code) throw new Unexpected(`the lowest possible bid is ${shown[0]} coins by now`);
            if (shown[0] !== code) {
                bot.betterClick(31);
                await this.pause(300);
                bot.editSign(String(code));
                window = await this.openWindow('Auction View');
                check();
                shown = coinAmounts(itemTitle(window.slots[31]));
            }
            if (shown.length !== 1 || shown[0] !== code) {
                throw new Unexpected(`the menu shows ${shown.join(' and ') || 'no amount'} instead of ${code} coins (${slotSays(window, 31)}). Menu: ${describeWindow(window)}`);
            }
            if (itemKind(window.slots[29]) !== 'gold_nugget') {
                throw new Unexpected(`there is no button to bid with (${slotSays(window, 29)}). Menu: ${describeWindow(window)}`);
            }
            const button = coinAmounts(itemText(window.slots[29]));
            if (button.some((value) => value !== code)) {
                throw new Unexpected(`the bid button names ${button.join(' and ')} coins, not ${code} (${slotSays(window, 29)})`);
            }

            bot.betterClick(29);
            let confirm = null;
            try {
                await betterOnce(bot, 'windowOpen', null, 4000);
                confirm = bot.currentWindow;
            } catch (e) {
                confirm = null;         // no further menu: the bid went straight in
            }
            if (confirm && getWindowName(confirm) !== 'Auction View') {
                await this.pause(300);
                check();
                const title = getWindowName(confirm) || '';
                const named = coinAmounts(itemText(confirm.slots[11]));
                if (!/confirm/i.test(title) || named.length === 0 || named.some((value) => value !== code)) {
                    throw new Unexpected(`the confirmation is not for ${code} coins (${slotSays(confirm, 11)}). Menu: ${describeWindow(confirm)}`);
                }
                bot.betterClick(11);
            }

            for (let waited = 0; waited < 5000; waited += 250) {
                const placed = said.find((line) => /bid of [\d,]+ coins placed/i.test(line) || /placed a bid/i.test(line));
                if (placed) {
                    const amounts = coinAmounts(placed);
                    return amounts.length === 0 || amounts[0] === code;
                }
                await this.pause(250);
            }
            return false;
        } finally {
            bot.off('message', listen);
        }
    }
}

module.exports = { CoflVerifier, pickAuction, coinAmounts, Unexpected, MAX_BID };
