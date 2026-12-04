// nijasc-tpm: checks of the hold (TPM-bot/Hold.js): while it is on the bot buys nothing, and
// a restart does not undo it. Run by CI before every build, like the others:
//
//     cd <an empty folder> && node --test --test-force-exit <repo>/tpm/test/hold.test.js

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { readHold, writeHold, fileFor } = require('../TPM-bot/Hold.js');
const { canFlip } = require('../TPM-bot/Telemetry.js');

test('the hold is written down and read back, for each account by itself', () => {
    const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'hold-'));
    assert.strictEqual(readHold('Tester', folder), false);              // nothing written: not on hold
    assert.strictEqual(writeHold('Tester', true, folder), true);
    assert.strictEqual(readHold('Tester', folder), true);
    assert.strictEqual(readHold('Other', folder), false);
    assert.strictEqual(writeHold('Tester', false, folder), true);
    assert.strictEqual(readHold('Tester', folder), false);
    assert.deepStrictEqual(fs.readdirSync(folder), ['hold-Tester.json']);        // no temporary file is left
    // a name cannot lead out of the folder
    assert.strictEqual(path.dirname(fileFor('../../etc/passwd', folder)), folder);
    assert.strictEqual(path.basename(fileFor('a b/c', folder)), 'hold-a_b_c.json');
});

test('a file that cannot be read means "not on hold": the bot does its normal work', () => {
    const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'hold-'));
    for (const content of ['', '{', '[]', 'null', '{"hold":"yes"}', '{"hold":1}', '{"other":true}']) {
        fs.writeFileSync(fileFor('Tester', folder), content);
        assert.strictEqual(readHold('Tester', folder), false, content);
    }
    fs.writeFileSync(fileFor('Tester', folder), '{"hold":true}');
    assert.strictEqual(readHold('Tester', folder), true);
    // a folder that is not there is made; one that cannot be made is said so, not thrown
    assert.strictEqual(writeHold('Tester', true, path.join(folder, 'deeper', 'still')), true);
    fs.writeFileSync(path.join(folder, 'a-file'), 'x');
    assert.strictEqual(writeHold('Tester', true, path.join(folder, 'a-file', 'below')), false);
});

test('a bot on hold is not flipping, wherever it stands', () => {
    const open = { websocket: { readyState: 1 } };
    const state = (value, hold) => ({ get: () => value, hold: hold });
    assert.strictEqual(canFlip(state(null, false), open), true);
    assert.strictEqual(canFlip(state(null, true), open), false);
    assert.strictEqual(canFlip(state('listing', true), open), false);
    assert.strictEqual(canFlip(state('listing', undefined), open), true);
});
