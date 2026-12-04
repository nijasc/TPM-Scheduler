// nijasc-tpm: checks of the lines TPM prints for the scheduler's flipping clock
// (TPM-bot/Telemetry.js, trackFlipping). Run by CI before every build, like the others:
//
//     cd <an empty folder> && node --test --test-force-exit <repo>/tpm/test/telemetry.test.js

const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter } = require('node:events');

const StateManager = require('../TPM-bot/StateManager.js');
const { trackFlipping, canFlip } = require('../TPM-bot/Telemetry.js');

const OPEN = 1;
const CLOSED = 3;

/* A bot with its real state machine, a stand-in for the connection to Coflnet, and
   everything trackFlipping says, without the colour codes. */
function setup() {
    const bot = new EventEmitter();
    bot.uuid = 'telemetry-test-no-such-file';
    const state = new StateManager(bot);
    const cofl = { websocket: { readyState: CLOSED } };
    const said = [];
    const stop = trackFlipping(bot, 'Notch', state, cofl, (line) => { said.push(line.replace(/§./g, '')); });
    return { bot, state, cofl, said, stop };
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

test('flipping means: where it flips, ready, and connected to Coflnet', () => {
    const open = { websocket: { readyState: OPEN } };
    const state = (value) => ({ get: () => value });
    assert.strictEqual(canFlip(state(null), open), true);
    assert.strictEqual(canFlip(state('buying'), open), true);           // at work is flipping
    assert.strictEqual(canFlip(state('listing'), open), true);
    assert.strictEqual(canFlip(state('moving'), open), false);          // on its way to the island
    assert.strictEqual(canFlip(state('getting ready'), open), false);   // still starting up
    assert.strictEqual(canFlip(state(null), { websocket: { readyState: CLOSED } }), false);
    assert.strictEqual(canFlip(state(null), { websocket: null }), false);
    assert.strictEqual(canFlip(state(null), null), false);
    assert.strictEqual(canFlip(null, open), false);
});

test('the first line comes at once, and says "off" while the bot is on its way', () => {
    const made = setup();
    try {
        assert.deepStrictEqual(made.said, ['[TPM] Flipping Notch off']);
    } finally {
        made.stop();
    }
});

test('a change of state is said the moment it happens, and only when it changes the answer', () => {
    const made = setup();
    try {
        made.cofl.websocket.readyState = OPEN;
        made.state.set('getting ready');
        assert.strictEqual(made.said.length, 1);                        // still not flipping: nothing new to say
        made.state.set(null);
        assert.deepStrictEqual(made.said.slice(1), ['[TPM] Flipping Notch on']);     // no waiting for a timer
        made.state.set('buying');
        made.state.set(null);
        made.state.set('listing');
        made.state.set(null);
        assert.strictEqual(made.said.length, 2);                        // at work all along
        made.state.set('moving');                                       // sent to the lobby
        assert.deepStrictEqual(made.said.slice(2), ['[TPM] Flipping Notch off']);
        made.state.set(null);
        assert.deepStrictEqual(made.said.slice(3), ['[TPM] Flipping Notch on']);
    } finally {
        made.stop();
    }
});

test('losing the connection to Coflnet is noticed within about a second', async () => {
    const made = setup();
    try {
        made.cofl.websocket.readyState = OPEN;
        made.state.set(null);
        assert.strictEqual(made.said.length, 2);
        made.cofl.websocket = { readyState: CLOSED };                   // a new socket that is not open yet
        await pause(1300);
        assert.deepStrictEqual(made.said.slice(2), ['[TPM] Flipping Notch off']);
        made.cofl.websocket.readyState = OPEN;
        await pause(1300);
        assert.deepStrictEqual(made.said.slice(3), ['[TPM] Flipping Notch on']);
    } finally {
        made.stop();
    }
});

test('the end of the bot ends the flipping, once, and nothing is said after it', async () => {
    const made = setup();
    made.cofl.websocket.readyState = OPEN;
    made.state.set(null);
    made.bot.emit('end');
    assert.deepStrictEqual(made.said.slice(2), ['[TPM] Flipping Notch off']);
    made.state.set('moving');
    made.state.set(null);
    made.stop();
    await pause(1200);
    assert.strictEqual(made.said.length, 3);
    assert.strictEqual(made.state.onChange, null);
});

test('a kick ends it too: the bot closes its connection before it resets its state', () => {
    const made = setup();
    try {
        made.cofl.websocket.readyState = OPEN;
        made.state.set(null);
        made.cofl.websocket.readyState = 2;                             // closing, as closeSocket() leaves it
        made.state.set(null);                                           // what the kick handler does next
        assert.deepStrictEqual(made.said.slice(2), ['[TPM] Flipping Notch off']);
    } finally {
        made.stop();
    }
});

test('a listener that fails does not disturb the state machine', () => {
    const bot = new EventEmitter();
    bot.uuid = 'telemetry-test-no-such-file';
    const state = new StateManager(bot);
    state.onChange = () => { throw new Error('boom'); };
    state.set('buying');
    assert.strictEqual(state.get(), 'buying');
});
