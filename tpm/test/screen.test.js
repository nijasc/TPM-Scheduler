// nijasc-tpm: checks of TPM-bot/Screen.js, which writes down what a player would have on the
// screen. Run by CI before every build, like the others:
//
//     cd <an empty folder> && node --test --test-force-exit <repo>/tpm/test/screen.test.js

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { EventEmitter } = require('node:events');

const compat = require('../TPM-bot/Compat.js');
const registry = require('prismarine-registry')(compat.MINECRAFT_VERSION);
const { Screen } = require('../TPM-bot/Screen.js');
const { Panel, itemView } = require('../TPM-bot/Panel.js');

function text(value) {
    return { type: 'string', value: value };
}

function compound(value) {
    return { type: 'compound', value: value };
}

/* An item as the server sends it. */
function thing(kind, name, data, count = 1) {
    const components = [{ type: 'custom_name', data: text(name) }];
    if (data) {
        const fields = {};
        for (const key of Object.keys(data)) fields[key] = text(data[key]);
        components.push({ type: 'custom_data', data: compound(fields) });
    }
    return { type: 1, count: count, metadata: 0, nbt: null, name: kind, displayName: kind, stackSize: 64, components: components };
}

/* A line of chat the way mineflayer hands it over. */
function said(legacy) {
    return { toMotd: () => legacy, toString: () => legacy.replace(/§./g, '') };
}

function screenBot() {
    const client = new EventEmitter();
    client.write = () => { };
    const bot = new EventEmitter();
    bot._client = client;
    bot.registry = registry;
    bot.username = 'Tester';
    compat.setup(bot);
    bot.health = 19.5;
    bot.food = 20;
    bot.quickBarSlot = 2;
    bot.entity = { position: { x: 10.123, y: 100, z: -41.987 } };
    bot.currentWindow = null;
    bot.inventory = { slots: new Array(46).fill(null) };
    bot.inventory.slots[36] = thing('diamond_sword', '§6Hyperion', { id: 'HYPERION', uuid: 'aaaa1111-2222' });
    bot.inventory.slots[9] = thing('paper', '§fEnchanted Paper', { id: 'ENCHANTED_PAPER' }, 16);
    bot.inventory.slots[44] = thing('nether_star', '§aSkyBlock Menu §7(Click)', { id: 'SKYBLOCK_MENU' });
    const lines = ['§712/04/26 §8m184AT', '§fPurse: §687,322,384', '§ewww.hypixel.net'];
    bot.scoreboard = {
        sidebar: {
            title: text('§e§lSKYBLOCK'),
            items: lines.map((line, index) => ({
                name: `§${index}`,
                displayName: { toMotd: () => `${line}§${index}`, getText: () => `${line.replace(/§./g, '')}§${index}` }
            }))
        }
    };
    return bot;
}

function folder() {
    return fs.mkdtempSync(path.join(os.tmpdir(), 'screen-'));
}

test('the picture has what a player would see, and nothing the bot works with', () => {
    const bot = screenBot();
    const screen = new Screen(bot, 'Tester', itemView, { state: { get: () => 'buying' }, folder: folder() });
    const shot = screen.snapshot();
    assert.strictEqual(shot.v, 1);
    assert.strictEqual(shot.name, 'Tester');
    assert.ok(Math.abs(shot.at - Date.now() / 1000) < 5);
    assert.deepStrictEqual([shot.state, shot.health, shot.food, shot.held], ['buying', 19.5, 20, 2]);
    assert.deepStrictEqual(shot.position, { x: 10.1, y: 100, z: -42 });
    // the scoreboard: its title, and every line with its colours and without its invisible name
    assert.strictEqual(shot.scoreboard.title.replace(/§./g, ''), 'SKYBLOCK');
    assert.ok(shot.scoreboard.title.includes('§e'), shot.scoreboard.title);
    assert.deepStrictEqual(shot.scoreboard.lines, ['§712/04/26 §8m184AT', '§fPurse: §687,322,384', '§ewww.hypixel.net']);
    assert.strictEqual(shot.window, null);                                      // no menu open
    assert.deepStrictEqual(shot.inventory.map((item) => [item.slot, item.name, item.count, item.tag]),
        [[9, 'Enchanted Paper', 16, 'ENCHANTED_PAPER'], [36, 'Hyperion', 1, 'HYPERION'], [44, 'SkyBlock Menu (Click)', 1, 'SKYBLOCK_MENU']]);
    assert.deepStrictEqual(Object.keys(shot.inventory[1]).sort(), ['color', 'count', 'icon', 'kind', 'name', 'slot', 'tag']);     // no uuid: a picture, not a handle
    assert.deepStrictEqual([shot.chat, shot.bar], [[], '']);
});

test('chat and the line above the hotbar are remembered as they arrive', () => {
    const bot = screenBot();
    const screen = new Screen(bot, 'Tester', itemView, { folder: folder() });
    bot.emit('message', said('§b[MVP§c+§b] Someone§f: hello'), 'chat');
    bot.emit('message', said('§6[Auction] §aSomeone §ebought §fHyperion'), 'system');
    bot.emit('message', said('§c1234/1234❤     §a500§a❈ Defense'), 'game_info');
    bot.emit('message', said('   '), 'chat');                                     // nothing to see: not a line
    bot.emit('message', said('§7' + 'x'.repeat(600)), 'system');
    let shot = screen.snapshot();
    assert.strictEqual(shot.chat.length, 3);
    assert.strictEqual(shot.chat[0], '§b[MVP§c+§b] Someone§f: hello');
    assert.strictEqual(shot.chat[2].length, 240);                                 // a wall of text is cut
    assert.strictEqual(shot.bar, '§c1234/1234❤     §a500§a❈ Defense');
    for (let index = 0; index < 30; index++) bot.emit('message', said(`line ${index}`), 'system');
    shot = screen.snapshot();
    assert.strictEqual(shot.chat.length, 14);                                     // as many as fit on a screen
    assert.deepStrictEqual([shot.chat[0], shot.chat[13]], ['line 16', 'line 29']);
    // after the bot's end nothing is listened for any more
    bot.emit('end');
    bot.emit('message', said('too late'), 'chat');
    assert.strictEqual(screen.snapshot().chat[13], 'line 29');
});

test('an open menu is on the picture, without the inventory below it', () => {
    const bot = screenBot();
    const screen = new Screen(bot, 'Tester', itemView, { folder: folder() });
    const slots = new Array(54 + 36).fill(null);
    slots[11] = thing('gold_block', '§aAuctions Browser');
    slots[15] = thing('golden_horse_armor', '§aManage Auctions');
    slots[60] = thing('diamond_sword', '§6In the inventory part', { id: 'HYPERION' });
    bot.currentWindow = { id: 3, title: text('Auction House'), slots: slots, inventoryStart: 54 };
    const shot = screen.snapshot();
    assert.strictEqual(shot.window.title, 'Auction House');
    assert.strictEqual(shot.window.size, 54);
    assert.deepStrictEqual(shot.window.items.map((item) => [item.slot, item.kind, item.name]),
        [[11, 'gold_block', 'Auctions Browser'], [15, 'golden_horse_armor', 'Manage Auctions']]);
});

test('whatever cannot be read is left out, and the rest is still a picture', () => {
    const bot = new EventEmitter();
    const screen = new Screen(bot, 'Tester', () => { throw new Error('no reader'); }, { folder: folder() });
    bot.inventory = { slots: [null, {}, {}] };
    bot.currentWindow = { title: null, slots: [{}, {}] };
    bot.scoreboard = { sidebar: { items: [{ name: 'a', displayName: null }] } };
    const shot = screen.snapshot();
    assert.deepStrictEqual([shot.health, shot.food, shot.held, shot.position, shot.state], [null, null, null, null, '']);
    assert.strictEqual(shot.scoreboard, null);
    assert.deepStrictEqual(shot.window, { title: '', size: 2, items: [] });
    assert.deepStrictEqual(shot.inventory, []);
    bot.emit('message', null, 'chat');
    bot.emit('message', undefined, undefined);
    assert.deepStrictEqual(screen.snapshot().chat, []);
});

test('it is written next to the panel data, and at once when the dashboard asks', async () => {
    const bot = screenBot();
    bot.chat = () => { };
    bot.betterClick = () => { };
    bot.betterWindowClose = () => { };
    const where = folder();
    const cofl = new EventEmitter();
    const state = { value: null, get() { return this.value; }, set(next) { this.value = next; }, setAction() { }, queueAdd() { } };
    const made = new Panel(bot, 'Tester', state, { currentAuctions: 0, maxSlots: 14, useRelist: true, ready: true },
        { getWs: () => cofl, handleCommand: () => { } }, { onIslandCheck: () => true },
        { folder: where, timers: false, pause: () => new Promise((resolve) => setTimeout(resolve, 1)), fetchPrice: async () => null });
    const file = path.join(where, 'screen-Tester.json');
    assert.strictEqual(fs.existsSync(file), false);
    made.lastScan = Date.now();                                                   // no look at the auction house in this check
    made.tick();                                                                  // the regular write
    const first = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.deepStrictEqual([first.v, first.name, first.scoreboard.lines.length], [1, 'Tester', 3]);
    fs.unlinkSync(file);
    bot.emit('message', said('§aa new line'), 'system');
    assert.strictEqual(await made.command('screenshot'), true);                   // the dashboard's button
    const second = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.deepStrictEqual(second.chat, ['§aa new line']);
    assert.strictEqual(JSON.parse(fs.readFileSync(path.join(where, 'panel-Tester.json'), 'utf8')).note.text, 'Wrote down what is on the screen.');
    assert.deepStrictEqual(fs.readdirSync(where).filter((name) => name.endsWith('.tmp')), []);
});
