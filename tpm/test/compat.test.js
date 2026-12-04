// nijasc-tpm: checks of TPM-bot/Compat.js, the layer between TPM and the current
// Minecraft protocol. Run by CI before every build:
//
//     cd <an empty folder> && node --test --test-force-exit <repo>/tpm/test/compat.test.js
//
// (from an empty folder because TPM's logger creates ./logs wherever it is loaded).
// The packets TPM writes itself are pushed through the real protocol definition of the
// version TPM joins as,
// so a field that is wrong or missing fails here and not on the server.

const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter } = require('node:events');

const compat = require('../TPM-bot/Compat.js');
const VERSION = compat.MINECRAFT_VERSION;
const registry = require('prismarine-registry')(VERSION);
const protocol = require('minecraft-protocol');

function text(value) {
    return { type: 'string', value: value };
}

function compound(value) {
    return { type: 'compound', value: value };
}

function fakeBot() {
    const client = new EventEmitter();
    client.written = [];
    client.write = (name, params) => { client.written.push({ name: name, params: params }); };
    client.state = 'play';
    const bot = new EventEmitter();
    bot._client = client;
    bot.registry = registry;
    bot.currentWindow = null;
    bot.said = [];
    bot.chat = (message) => { bot.said.push(message); };
    compat.setup(bot);
    return bot;
}

function item(name, components) {
    return { type: 1, count: 1, metadata: 0, nbt: null, name: name, displayName: name, stackSize: 64, slot: 31, components: components || [] };
}

/* Write a packet with the real serializer and read it back. */
function roundTrip(name, params) {
    const serializer = protocol.createSerializer({ state: 'play', isServer: false, version: VERSION });
    const deserializer = protocol.createDeserializer({ state: 'play', isServer: true, version: VERSION });
    const buffer = serializer.createPacketBuffer({ name: name, params: params });
    const parsed = deserializer.parsePacketBuffer(buffer).data;
    assert.strictEqual(parsed.name, name);
    return parsed.params;
}

test('this is a version Hypixel lets into SkyBlock, and every library below TPM knows it', () => {
    assert.strictEqual(VERSION, '26.3');
    // The data really is that version's: a registry that fell back to another one would
    // write packets the server cannot read.
    assert.strictEqual(registry.version.minecraftVersion, VERSION);
    assert.ok(registry.version.version >= 776, 'Hypixel wants 26.2 (protocol 776) or later for SkyBlock');
    assert.ok(registry.supportFeature('itemsWithComponents'));
    assert.ok(registry.supportFeature('stateIdUsed'));
    // mineflayer refuses to start on a version newer than the newest it was tested with ...
    assert.ok(require('mineflayer/lib/version').testedVersions.includes(VERSION), 'mineflayer does not know ' + VERSION);
    assert.ok(protocol.supportedVersions.includes(VERSION), 'minecraft-protocol does not know ' + VERSION);
    // ... and it cannot create a bot without a chunk format for it. (Asked for the way
    // mineflayer asks: the copy it would load, with the version's name.)
    const chunk = require(require.resolve('prismarine-chunk', { paths: [require('node:path').dirname(require.resolve('mineflayer'))] }));
    assert.doesNotThrow(() => chunk(VERSION));
});

test('window titles in every shape the server has used', () => {
    fakeBot();
    assert.strictEqual(compat.windowTitle(text('BIN Auction View')), 'BIN Auction View');
    const withExtra = compound({ text: text(''), extra: { type: 'list', value: { type: 'compound', value: [{ text: text('Confirm Purchase') }] } } });
    assert.strictEqual(compat.windowTitle(withExtra), 'Confirm Purchase');
    assert.strictEqual(compat.windowTitle('{"italic":false,"extra":[{"text":"Auction View"}],"text":""}'), 'Auction View');
    assert.strictEqual(compat.windowTitle(text('§8Create Auction')), 'Create Auction');
    assert.strictEqual(compat.windowTitle(null), null);
    assert.strictEqual(compat.windowTitle(undefined), null);
});

test('messages from the server count as chat, the action bar does not', () => {
    assert.strictEqual(compat.isChat('chat'), true);
    assert.strictEqual(compat.isChat('system'), true);
    assert.strictEqual(compat.isChat('game_info'), false);
    assert.strictEqual(compat.isChat(undefined), false);
});

test('items keep the names TPM knows them by', () => {
    assert.strictEqual(compat.itemKind(item('red_bed')), 'bed');
    assert.strictEqual(compat.itemKind(item('white_bed')), 'bed');
    assert.strictEqual(compat.itemKind(item('gray_stained_glass_pane')), 'stained_glass_pane');
    assert.strictEqual(compat.itemKind(item('black_stained_glass_pane')), 'stained_glass_pane');
    for (const same of ['gold_nugget', 'gold_block', 'potato', 'poisonous_potato', 'feather', 'emerald_block', 'cauldron']) {
        assert.strictEqual(compat.itemKind(item(same)), same);
    }
    assert.strictEqual(compat.itemKind(null), null);
    assert.strictEqual(compat.itemKind(undefined), undefined);
});

test('item components read like the 1.8 tag', () => {
    fakeBot();
    const price = item('gold_nugget', [
        { type: 'custom_name', data: compound({ text: text('Item price: 1,234,567 coins'), color: text('gold') }) },
        { type: 'lore', data: [text('Seller: Someone'), compound({ text: text('Sold for: '), extra: { type: 'list', value: { type: 'compound', value: [{ text: text('5,000 coins'), color: text('gold') }] } } })] },
        { type: 'custom_data', data: compound({ id: text('HYPERION'), uuid: text('1111-2222') }) }
    ]);
    const tag = compat.nbtOf(price);
    const name = tag.value.display.value.Name.value;
    assert.ok(name.includes('1,234,567'), name);
    assert.strictEqual(name.replace(/§./g, ''), 'Item price: 1,234,567 coins');
    const lore = tag.value.display.value.Lore.value.value;
    assert.strictEqual(lore.length, 2);
    assert.strictEqual(lore[0].replace(/§./g, ''), 'Seller: Someone');
    assert.strictEqual(lore[1].replace(/§./g, ''), 'Sold for: 5,000 coins');
    assert.strictEqual(tag.value.ExtraAttributes.value.id.value, 'HYPERION');
    assert.strictEqual(tag.value.ExtraAttributes.value.uuid.value, '1111-2222');
    assert.strictEqual(compat.nbtOf(price), tag);        // built once per item
});

test('colours given as #rrggbb leave nothing behind in names and prices', () => {
    fakeBot();
    const line = compound({ text: text('Sold for: '), color: text('#55ff55'), extra: { type: 'list', value: { type: 'compound', value: [{ text: text('5,000 coins'), color: text('#ffaa00') }] } } });
    const sold = item('gold_block', [{ type: 'custom_name', data: line }, { type: 'lore', data: [line] }]);
    const tag = compat.nbtOf(sold);
    const strip = (value) => value.replace(/§./g, '');
    assert.strictEqual(strip(tag.value.display.value.Name.value), 'Sold for: 5,000 coins');
    assert.strictEqual(strip(tag.value.display.value.Lore.value.value[0]), 'Sold for: 5,000 coins');
    assert.strictEqual(strip(compat.legacyText(line)).replace(/\D/g, ''), '5000');
    assert.strictEqual(compat.plainText(line), 'Sold for: 5,000 coins');
});

test('SkyBlock data one level down, other name components and bare items', () => {
    fakeBot();
    const nested = item('diamond_sword', [{ type: 'minecraft:custom_data', data: compound({ ExtraAttributes: compound({ id: text('ASPECT_OF_THE_END') }) }) }]);
    assert.strictEqual(compat.nbtOf(nested).value.ExtraAttributes.value.id.value, 'ASPECT_OF_THE_END');
    const named = item('paper', [{ type: 'item_name', data: text('Create Auction') }]);
    assert.strictEqual(compat.nbtOf(named).value.display.value.Name.value.replace(/§./g, ''), 'Create Auction');
    assert.strictEqual(compat.nbtOf(named).value.ExtraAttributes, undefined);
    assert.strictEqual(compat.nbtOf(item('stone', [])), null);
    assert.strictEqual(compat.nbtOf(null), null);
    assert.strictEqual(compat.nbtOf(undefined), null);
    // an item that still has a real 1.8 tag is handed back as it is
    const old = { name: 'gold_nugget', nbt: compound({ display: compound({ Name: text('§6Old') }) }) };
    assert.strictEqual(compat.nbtOf(old), old.nbt);
});

test('the inventory is written out the way Coflnet reads it', () => {
    fakeBot();
    const sword = item('diamond_sword', [{ type: 'custom_data', data: compound({ id: text('HYPERION') }) }]);
    const window = { id: 0, type: 'minecraft:inventory', title: text('Inventory'), slots: [null, sword], inventoryStart: 9, inventoryEnd: 45, hotbarStart: 36, craftingResultSlot: 0 };
    const written = JSON.parse(JSON.stringify(compat.legacyWindow(window)));
    assert.strictEqual(written.slots[0], null);
    assert.strictEqual(written.slots[1].name, 'diamond_sword');
    assert.strictEqual(written.slots[1].nbt.value.ExtraAttributes.value.id.value, 'HYPERION');
    assert.strictEqual(written.title, 'Inventory');
    assert.strictEqual(written.inventoryStart, 9);
});

test('kick reasons become one line of text', () => {
    fakeBot();
    assert.strictEqual(compat.reasonText(text('You logged in from another location!')), 'You logged in from another location!');
    assert.strictEqual(compat.reasonText('{"text":"Server closed"}'), 'Server closed');
    assert.strictEqual(compat.reasonText('plain words'), 'plain words');
    assert.strictEqual(compat.reasonText(text('You are temporarily banned\nfor 29d')), 'You are temporarily banned for 29d');
    assert.strictEqual(typeof compat.reasonText({ odd: true }), 'string');
});

test('a click names the window and its state, and is a packet the protocol accepts', () => {
    const bot = fakeBot();
    bot.currentWindow = { id: 5 };
    bot._client.emit('window_items', { windowId: 5, stateId: 7, items: [] });
    assert.strictEqual(compat.clickSlot(bot, 31), true);
    bot._client.emit('set_slot', { windowId: 5, stateId: 9, slot: 3 });
    compat.clickSlot(bot, 11, 0, 0, 6);          // ahead, into the window that opens next
    compat.clickSlot(bot, 40, 0, 1);             // shift click
    const [first, second, third] = bot._client.written;
    assert.deepStrictEqual(first, { name: 'window_click', params: { windowId: 5, stateId: 7, slot: 31, mouseButton: 0, mode: 0, changedSlots: [], cursorItem: undefined } });
    assert.strictEqual(second.params.windowId, 6);
    assert.strictEqual(second.params.stateId, 9);
    assert.strictEqual(third.params.mode, 1);

    const read = roundTrip('window_click', first.params);
    assert.strictEqual(read.windowId, 5);
    assert.strictEqual(read.stateId, 7);
    assert.strictEqual(read.slot, 31);
    assert.strictEqual(read.mouseButton, 0);
    assert.strictEqual(read.mode, 0);
    assert.deepStrictEqual(read.changedSlots, []);
    assert.ok(read.cursorItem === undefined || read.cursorItem === null);

    bot.currentWindow = null;                    // no window: the player's own inventory
    compat.clickSlot(bot, 36, 0, 2);
    assert.strictEqual(bot._client.written[3].params.windowId, 0);
    assert.strictEqual(bot._client.written[3].params.mode, 2);
});

test('a sign is answered where the server opened it, once, in plain text', () => {
    const bot = fakeBot();
    bot._client.emit('open_sign_entity', { location: { x: 10, y: 64, z: -3 }, isFrontText: true });
    compat.writeSign(bot, '"1234567"');
    assert.strictEqual(bot._client.written.length, 1);
    const sent = bot._client.written[0];
    assert.strictEqual(sent.name, 'update_sign');
    assert.strictEqual(sent.params.text1, '1234567');
    assert.deepStrictEqual(sent.params.location, { x: 10, y: 64, z: -3 });
    assert.strictEqual(sent.params.isFrontText, true);

    const read = roundTrip('update_sign', sent.params);
    assert.strictEqual(read.text1, '1234567');
    assert.strictEqual(read.isFrontText, true);      // 26.3 moved it behind the four lines
    assert.strictEqual(read.text4, '     hours     ');
    assert.strictEqual(read.location.x, 10);
    assert.strictEqual(read.location.y, 64);
    assert.strictEqual(read.location.z, -3);

    compat.writeSign(bot, '6');                  // that sign is used up: nothing more is typed on it
    assert.strictEqual(bot._client.written.length, 1);
});

test('a sign that opens a moment after the click is still answered', async () => {
    const bot = fakeBot();
    compat.writeSign(bot, '12');
    assert.strictEqual(bot._client.written.length, 0);
    bot._client.emit('open_sign_entity', { location: { x: 1, y: 2, z: 3 }, isFrontText: true });
    await new Promise((resolve) => setTimeout(resolve, 200));
    assert.strictEqual(bot._client.written.length, 1);
    assert.strictEqual(bot._client.written[0].params.text1, '12');
});

test('a new window forgets a sign that was never answered', () => {
    const bot = fakeBot();
    bot._client.emit('open_sign_entity', { location: { x: 1, y: 2, z: 3 }, isFrontText: true });
    bot._client.emit('open_window', { windowId: 8, inventoryType: 5, windowTitle: text('Auction House') });
    compat.writeSign(bot, '500');
    assert.strictEqual(bot._client.written.length, 0);
});

test('chat goes through the bot and never throws', () => {
    const bot = fakeBot();
    assert.strictEqual(compat.sendChat(bot, '/skyblock'), true);
    assert.deepStrictEqual(bot.said, ['/skyblock']);
    bot.chat = () => { throw new Error('not in the game yet'); };
    assert.strictEqual(compat.sendChat(bot, '/is'), false);
});

test('the command behind a clickable message is found wherever the click sits', () => {
    // 1.8: on the message itself
    assert.strictEqual(compat.clickCommand({ clickEvent: { action: 'run_command', value: '/viewauction 0123' } }), '/viewauction 0123');
    // current versions: click_event with a command, on a part of the message, slash optional
    const parts = { json: { text: '', extra: [{ text: '[Auction] ' }, { text: 'CLICK', click_event: { action: 'run_command', command: 'viewauction 4567' } }] } };
    assert.strictEqual(compat.clickCommand(parts), '/viewauction 4567');
    const nested = { json: { text: '', extra: [{ text: 'a', extra: [{ text: 'b', clickEvent: { action: 'run_command', value: '/viewauction 89ab' } }] }] } };
    assert.strictEqual(compat.clickCommand(nested), '/viewauction 89ab');
    assert.strictEqual(compat.clickCommand({ json: { text: 'no click here', extra: [{ text: 'x' }, 'plain'] } }), null);
    assert.strictEqual(compat.clickCommand({ json: { click_event: { action: 'open_url', url: 'https://example.com' } } }), null);
    assert.strictEqual(compat.clickCommand(null), null);
    assert.strictEqual(compat.clickCommand(undefined), null);
    assert.strictEqual(compat.clickCommand('text'), null);
});

test('a menu is described in one line', () => {
    fakeBot();
    const named = (name, title) => item(name, [{ type: 'custom_name', data: text(title) }]);
    const slots = new Array(63).fill(null);
    slots[4] = item('black_stained_glass_pane', []);                // filler: says nothing
    slots[13] = named('emerald_block', '§aProfile: §eApple');
    slots[31] = named('gold_ingot', 'Bid Amount: 868 coins');
    slots[40] = named('diamond_sword', 'In the player inventory');  // below the menu
    const line = compat.describeWindow({ title: text('Auction View'), slots: slots, inventoryStart: 27 + 9 });
    assert.strictEqual(line, '"Auction View": 13=emerald_block "Profile: Apple" | 31=gold_ingot "Bid Amount: 868 coins"');
    assert.strictEqual(compat.describeWindow(null), 'no menu open');
    assert.strictEqual(compat.describeWindow({ title: text('Empty'), slots: [null, null], inventoryStart: 2 }), '"Empty": nothing named');
});

test('an error says where it was thrown', () => {
    let caught = null;
    try {
        undefined.find(() => true);
    } catch (e) {
        caught = e;
    }
    assert.match(compat.whereThrown(caught), /^compat\.test\.js:\d+:\d+$/);
    assert.strictEqual(compat.whereThrown(null), '');
    assert.strictEqual(compat.whereThrown('just text'), '');
    assert.strictEqual(compat.whereThrown({ stack: 'Error: x' }), '');
});

test('one item in the shape Coflnet prices it', () => {
    fakeBot();
    const sword = item('diamond_sword', [{ type: 'custom_data', data: compound({ id: text('HYPERION') }) }]);
    const written = JSON.parse(JSON.stringify(compat.legacyItem(sword)));
    assert.strictEqual(written.name, 'diamond_sword');
    assert.strictEqual(written.count, 1);
    assert.strictEqual(written.nbt.value.ExtraAttributes.value.id.value, 'HYPERION');
    assert.strictEqual(written.components, undefined);
    assert.strictEqual(compat.legacyItem(null), null);
});
