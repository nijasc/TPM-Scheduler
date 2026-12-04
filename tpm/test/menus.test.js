// nijasc-tpm: runs TPM's way of reading menus against the menus in test/menus/, which are
// recordings of what the server really sent (see test/menus/README.md). Every file there is
// checked; adding a recording adds a check. Run by CI before every build.

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const { EventEmitter } = require('node:events');

const compat = require('../TPM-bot/Compat.js');
const registry = require('prismarine-registry')(compat.MINECRAFT_VERSION);
const { toWindow } = require('../TPM-bot/Recorder.js');
const { itemView, auctionView } = require('../TPM-bot/Panel.js');
const { getSlotLore, noColorCodes } = require('../TPM-bot/Utils.js');

const FOLDER = path.join(__dirname, 'menus');
const FILES = fs.existsSync(FOLDER) ? fs.readdirSync(FOLDER).filter((file) => file.endsWith('.json')).sort() : [];

function plain(value) {
    return (noColorCodes(String(value || '')) || '').trim();
}

function reader() {
    const bot = new EventEmitter();
    bot._client = new EventEmitter();
    bot.registry = registry;
    compat.setup(bot);       // loads what turns the server's text into plain text
}

test('there are menus to check', () => {
    assert.ok(FILES.length >= 1, 'test/menus holds no recording');
});

for (const file of FILES) {
    test(`${file} is read the way it was when it was recorded`, () => {
        reader();
        const recording = JSON.parse(fs.readFileSync(path.join(FOLDER, file), 'utf8'));
        assert.strictEqual(recording.v, 1);
        assert.ok(Array.isArray(recording.slots) && recording.slots.length === recording.inventoryStart, 'one entry per slot of the menu');
        const window = toWindow(recording);
        assert.strictEqual(compat.windowTitle(window.title), recording.title);
        assert.strictEqual(typeof compat.describeWindow(window), 'string');
        for (const entry of recording.slots) {
            if (!entry) continue;
            const item = window.slots[entry.slot];
            const view = itemView(item, entry.slot);
            assert.ok(view, `slot ${entry.slot}`);
            assert.strictEqual(view.kind, entry.name);
            if (entry.says.name) assert.strictEqual(view.name, entry.says.name.slice(0, 80), `name in slot ${entry.slot}`);
            assert.deepStrictEqual((getSlotLore(item) || []).map(plain), entry.says.lore, `lore in slot ${entry.slot}`);
        }
        // the menus TPM acts on have what it looks for
        if (recording.title.includes('Manage Auctions')) {
            const auctions = recording.slots.filter(Boolean).map((entry) => auctionView(window.slots[entry.slot], entry.slot)).filter(Boolean);
            assert.ok(auctions.length >= 1, 'a list of auctions without a single auction');
            for (const auction of auctions) {
                assert.ok(['active', 'sold', 'expired', 'ended'].includes(auction.status), auction.status);
                assert.ok(auction.price > 0, `no price for ${auction.name}`);
                if (auction.status === 'active') assert.ok(auction.ends > 0, `no end for ${auction.name}`);
            }
        }
        if (recording.title.includes('Auction House') && !recording.title.includes('Manage')) {
            const button = itemView(window.slots[15], 15);
            assert.ok(button && /Auction/.test(button.name), 'slot 15 is neither "Manage Auctions" nor "Create Auction"');
        }
    });
}

test('the example says what TPM expects of its own auctions', () => {
    reader();
    const window = toWindow(JSON.parse(fs.readFileSync(path.join(FOLDER, 'example-manage-auctions.json'), 'utf8')));
    const seen = [10, 11, 12, 22].map((slot) => auctionView(window.slots[slot], slot));
    assert.deepStrictEqual(seen.map((entry) => (entry ? [entry.name, entry.status, entry.price, entry.tag] : null)), [
        ['Hyperion', 'active', 1250000, 'HYPERION'], ['Treecapitator', 'sold', 900000, 'TREECAPITATOR_AXE'],
        ['Terminator', 'expired', 2000000, 'TERMINATOR'], null
    ]);
    assert.strictEqual(seen[1].buyer, 'Someone');
});
