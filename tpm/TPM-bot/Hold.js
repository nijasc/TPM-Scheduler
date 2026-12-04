const fs = require('fs');
const path = require('path');
const { debug } = require('../logger.js');

// nijasc-tpm: the hold. While it is on the bot buys nothing: flips that arrive are let go.
// Everything else goes on (selling, collecting, relisting), which is what selling out needs:
// coins must come in and none go out.
//
// It is switched from the dashboard ("/nt hold on", "/nt hold off", see Panel.js) and written
// down in SavedData/hold-<account>.json, because TPM is restarted every hour and a bot that
// forgets the hold on a restart would spend what was just sold. The file is read before
// anything of the bot is started, so there is no moment in which it would buy.
//
// A file that cannot be read means "not holding": the bot's normal work must not depend on it.

function fileFor(name, folder) {
    const base = folder || path.join(process.pkg ? path.dirname(process.execPath) : __dirname, 'SavedData');
    return path.join(base, `hold-${String(name).replace(/[^A-Za-z0-9_]/g, '_')}.json`);
}

/* Whether the account is on hold, as it was last written down. */
function readHold(name, folder) {
    try {
        const data = JSON.parse(fs.readFileSync(fileFor(name, folder), 'utf8'));
        return Boolean(data && data.hold === true);
    } catch (e) {
        return false;
    }
}

/* Write the hold down. Returns whether that worked. */
function writeHold(name, hold, folder) {
    try {
        const file = fileFor(name, folder);
        fs.mkdirSync(path.dirname(file), { recursive: true });
        const temporary = `${file}.${process.pid}.tmp`;
        fs.writeFileSync(temporary, JSON.stringify({ hold: Boolean(hold), at: Math.round(Date.now() / 1000) }));
        fs.renameSync(temporary, file);
        return true;
    } catch (e) {
        debug(`Could not write the hold down: ${e}`);
        return false;
    }
}

module.exports = { readHold, writeHold, fileFor };
