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

module.exports = { startTelemetry };
