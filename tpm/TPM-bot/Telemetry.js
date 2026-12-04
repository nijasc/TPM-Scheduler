const { logmc } = require('../logger.js');

// nijasc-tpm: every half minute, one line that says how fast the server ticks and how
// late this program's own timers fire:
//
//     [TPM] Stats <account> tps=19.98 lag=3
//
// tps  ticks per second of the server the bot is on (20 is full speed, ? = not known
//      yet). The server sends its age in ticks once a second; this compares how far
//      that moved with how much real time passed.
// lag  the worst delay, in milliseconds, of a timer that should fire every half
//      second. It is high when this program or the machine is too busy.
//
// nijasc-tpm reads the line for the Network tab of its dashboard and keeps it out of
// the console it shows. Nothing here may ever disturb the bot: every step is guarded.

const REPORT_EVERY = 30000;
const LAG_PROBE_EVERY = 500;

function startTelemetry(bot, ign) {
    let lastAge = null;
    let lastAt = null;
    let worstLag = 0;
    let expected = Date.now() + LAG_PROBE_EVERY;

    const lagTimer = setInterval(() => {
        const late = Date.now() - expected;
        if (late > worstLag) worstLag = late;
        expected = Date.now() + LAG_PROBE_EVERY;
    }, LAG_PROBE_EVERY);

    const reportTimer = setInterval(() => {
        try {
            const now = Date.now();
            const age = bot && bot.time ? Number(bot.time.age) : NaN;
            let tps = '?';
            if (Number.isFinite(age)) {
                if (lastAge !== null && now > lastAt) {
                    const ticks = age - lastAge;
                    const seconds = (now - lastAt) / 1000;
                    // A change of server (lobby, island) starts the count somewhere else: skip that once.
                    if (ticks > 0 && ticks <= seconds * 21) tps = Math.min(20, ticks / seconds).toFixed(2);
                }
                lastAge = age;
                lastAt = now;
            }
            const lag = Math.max(0, Math.round(worstLag));
            worstLag = 0;
            logmc(`§6[§bTPM§6] §8Stats ${ign} tps=${tps} lag=${lag}`);
        } catch (e) {
            // statistics are never worth a crash
        }
    }, REPORT_EVERY);

    const stop = () => {
        clearInterval(lagTimer);
        clearInterval(reportTimer);
    };

    try {
        bot.once('end', stop);
    } catch (e) {
        stop();
    }
    return stop;
}

// nijasc-tpm: and one line whenever the bot starts or stops being able to flip:
//
//     [TPM] Flipping <account> on
//     [TPM] Flipping <account> off
//
// "on" means: where it flips (not on its way there, not still getting ready after a
// start) and connected to Coflnet, where the flips come from. nijasc-tpm adds the time
// between an "on" and the next "off" up to how long the account really flipped, so the
// moments matter: a change of the bot's state is said the instant it happens (the state
// tells, see StateManager.set), the connection to Coflnet is looked at once a second.
// The first line comes right away, so that nijasc-tpm knows this TPM says it at all.

const NOT_FLIPPING = ['moving', 'getting ready', 'DEAAAATHHH'];
const SOCKET_OPEN = 1;      // WebSocket.OPEN
const LOOK_EVERY = 1000;

function canFlip(state, cofl) {
    const now = state && typeof state.get === 'function' ? state.get() : 'moving';
    if (NOT_FLIPPING.includes(now)) return false;
    if (state.hold) return false;       // on hold it buys nothing (Hold.js): that is not flipping
    return Boolean(cofl && cofl.websocket && cofl.websocket.readyState === SOCKET_OPEN);
}

function trackFlipping(bot, ign, state, cofl, say = logmc) {
    let on = null;
    let over = false;

    const look = () => {
        if (over) return;
        try {
            const now = canFlip(state, cofl);
            if (now === on) return;
            on = now;
            say(`§6[§bTPM§6] §8Flipping ${ign} ${now ? 'on' : 'off'}`);
        } catch (e) {
            // the time flipped is never worth a crash
        }
    };

    const timer = setInterval(look, LOOK_EVERY);

    const stop = () => {
        if (over) return;
        over = true;
        clearInterval(timer);
        try {
            if (state && state.onChange === look) state.onChange = null;
            if (on) say(`§6[§bTPM§6] §8Flipping ${ign} off`);
        } catch (e) {
            // see above
        }
        on = false;
    };

    try {
        state.onChange = look;
        bot.once('end', stop);
    } catch (e) {
        // without a state or a bot there is nothing to time
    }
    look();
    return stop;
}

module.exports = { startTelemetry, trackFlipping, canFlip };
