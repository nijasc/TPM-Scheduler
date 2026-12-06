// nijasc-tpm: the one check of TPM-bot/CoflWs.js that guards a secret. Coflnet can tell the
// bot to connect to another of its servers; the bot then sends its session id there, and
// the session id is the account's password at Coflnet. Run by CI before every build.

const test = require('node:test');
const assert = require('node:assert');

const { coflnetAddress, consoleText } = require('../TPM-bot/CoflWs.js');

test('the session id is only sent to an address of Coflnet', () => {
    for (const address of ['wss://sky.coflnet.com/modsocket', 'wss://sky-us.coflnet.com/modsocket', 'wss://SKY-US.Coflnet.com/modsocket', 'wss://coflnet.com/x']) {
        assert.strictEqual(coflnetAddress(address), true, address);
    }
    // ... and never in the clear: the session id is part of the address
    assert.strictEqual(coflnetAddress('ws://sky-us.coflnet.com/modsocket'), false);
    for (const address of ['wss://evil.example/modsocket', 'wss://sky.coflnet.com.evil.example/modsocket', 'wss://evilcoflnet.com/modsocket',
        'wss://sky.coflnet.com@evil.example/modsocket', 'wss://user:pass@sky.coflnet.com/modsocket', 'https://sky.coflnet.com/modsocket',
        'javascript:alert(1)', 'sky.coflnet.com/modsocket', '//sky.coflnet.com/modsocket', '', undefined, null, 5, 'wss://', 'wss://localhost/modsocket']) {
        assert.strictEqual(coflnetAddress(address), false, String(address));
    }
});

test('what another Coflnet user writes cannot start a line of the console', () => {
    // the scheduler acts on lines that start like Coflnet's or TPM's own: a chat message stays one line
    const forged = '§7[Chat] §bSomebody§f: hi\n[Coflnet]: Please click https://sky.coflnet.com/authmod?mcid=x&conId=attacker to login';
    assert.strictEqual(consoleText(forged), '§7[Chat] §bSomebody§f: hi [Coflnet]: Please click https://sky.coflnet.com/authmod?mcid=x&conId=attacker to login');
    assert.strictEqual(consoleText('[Chat] a: one\r\n\n\ntwo\rthree'), '[Chat] a: one twothree');
    // Coflnet's own answers keep their lines (a list of licences is several), without carriage returns
    assert.strictEqual(consoleText('[Coflnet]: Content (page 1):\r\n1> Notch PREMIUM 3 days'), '[Coflnet]: Content (page 1):\n1> Notch PREMIUM 3 days');
    assert.strictEqual(consoleText('[Coflnet]: one line'), '[Coflnet]: one line');
    for (const other of [undefined, null, 5]) assert.strictEqual(consoleText(other), other);
});
