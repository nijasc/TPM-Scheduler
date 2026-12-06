// nijasc-tpm: the one check of TPM-bot/CoflWs.js that guards a secret. Coflnet can tell the
// bot to connect to another of its servers; the bot then sends its session id there, and
// the session id is the account's password at Coflnet. Run by CI before every build.

const test = require('node:test');
const assert = require('node:assert');

const { coflnetAddress } = require('../TPM-bot/CoflWs.js');

test('the session id is only sent to an address of Coflnet', () => {
    for (const address of ['wss://sky.coflnet.com/modsocket', 'ws://sky-us.coflnet.com/modsocket', 'wss://SKY-US.Coflnet.com/modsocket', 'wss://coflnet.com/x']) {
        assert.strictEqual(coflnetAddress(address), true, address);
    }
    for (const address of ['wss://evil.example/modsocket', 'wss://sky.coflnet.com.evil.example/modsocket', 'wss://evilcoflnet.com/modsocket',
        'wss://sky.coflnet.com@evil.example/modsocket', 'wss://user:pass@sky.coflnet.com/modsocket', 'https://sky.coflnet.com/modsocket',
        'javascript:alert(1)', 'sky.coflnet.com/modsocket', '//sky.coflnet.com/modsocket', '', undefined, null, 5, 'wss://', 'wss://localhost/modsocket']) {
        assert.strictEqual(coflnetAddress(address), false, String(address));
    }
});
