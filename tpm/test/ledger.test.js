// nijasc-tpm: checks of TPM-bot/Ledger.js, which remembers what each listed item cost so
// that a sale can say what it really earned, and of the line TPM prints for every flip.
// Run by CI before every build, from an empty folder.

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { Ledger, listingFee, collected, realProfit, breakEven, planCut, nameKey } = require('../TPM-bot/Ledger.js');
const MessageHandler = require('../TPM-bot/MessageHandler.js');
const { flipText } = MessageHandler;

const HYPERION = 'aaaa1111-2222-3333-4444-555566667777';
const TERMINATOR = 'bbbb1111-2222-3333-4444-555566667777';
const AXE = 'cccc1111-2222-3333-4444-555566667777';
const HOUR = 3600 * 1000;

function ledger(folder) {
    return new Ledger('Tester', { folder: folder || fs.mkdtempSync(path.join(os.tmpdir(), 'ledger-')) });
}

test("Hypixel's fees", () => {
    assert.strictEqual(listingFee(5_000_000), 50_000);              // 1%
    assert.strictEqual(listingFee(9_999_999), 100_000);
    assert.strictEqual(listingFee(10_000_000), 200_000);            // 2% from ten million
    assert.strictEqual(listingFee(100_000_000), 2_500_000);         // 2.5% from a hundred million
    assert.strictEqual(listingFee(0), 0);
    assert.strictEqual(listingFee(-5), 0);
    assert.strictEqual(listingFee(NaN), 0);
    assert.strictEqual(collected(999_999), 999_999);                // nothing is kept below a million
    assert.strictEqual(collected(1_000_000), 1_000_000);
    assert.strictEqual(collected(1_005_000), 1_000_000);            // never pushed below the million
    assert.strictEqual(collected(2_000_000), 1_980_000);            // 1% from there on
    assert.strictEqual(collected(0), 0);
    assert.strictEqual(collected(undefined), 0);
});

test('what a sale earned, and the price below which it loses', () => {
    assert.strictEqual(realProfit({ paid: 900, fees: 12 }, 1200), 288);
    assert.strictEqual(realProfit({ paid: 45_000_000, fees: 1_200_000 }, 60_000_000), 59_400_000 - 1_200_000 - 45_000_000);
    assert.strictEqual(realProfit({ paid: 2_000_000, fees: 20_000 }, 1_500_000), 1_485_000 - 20_000 - 2_000_000);    // a loss is a loss
    assert.strictEqual(realProfit({ paid: null, fees: 12 }, 1200), null);                                            // cost unknown
    assert.strictEqual(realProfit(null, 1200), null);
    for (const entry of [{ paid: 1_000_000, fees: 10_100 }, { paid: 500, fees: 5 }, { paid: 80_000_000, fees: 2_400_000 }, { paid: 0, fees: 0 }]) {
        const owed = entry.paid + entry.fees;
        const price = breakEven(entry);
        assert.ok(collected(price) - listingFee(price) - owed >= 0, `listing at ${price} must not lose`);
        if (price > 1000) assert.ok(collected(price - 1000) - listingFee(price - 1000) - owed < 0, `${price} is not far above the lowest such price`);
        assert.ok(price >= owed);
    }
    assert.strictEqual(breakEven({ paid: null, fees: 5 }), null);
});

test('names are compared the way chat writes them', () => {
    assert.strictEqual(nameKey('§6Heroic Hyperion §6✪✪'), 'heroic hyperion ✪✪');
    assert.strictEqual(nameKey('§f4x Enchanted Paper'), 'enchanted paper');
    assert.strictEqual(nameKey('Mr. Stick!'), 'mr stick');
    assert.strictEqual(nameKey(null), '');
    assert.strictEqual(nameKey(undefined), '');
});

test('a flip from buying to selling', () => {
    const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'ledger-'));
    const book = ledger(folder);
    const bought = Date.now() - 2 * HOUR;
    const entry = book.listed({ uuid: HYPERION, name: 'Hyperion', tag: 'HYPERION', price: 60_000_000, paid: 45_000_000, finder: 'SNIPER', bought: bought });
    assert.deepStrictEqual([entry.paid, entry.fees, entry.price, entry.cuts, entry.finder], [45_000_000, 1_200_000, 60_000_000, 0, 'SNIPER']);
    // it survives a restart
    const again = ledger(folder);
    assert.strictEqual(again.items.length, 1);
    assert.strictEqual(again.find(HYPERION).paid, 45_000_000);
    // and the sale says what it earned
    const sale = again.sold({ name: '§6Hyperion', price: 60_000_000 });
    assert.strictEqual(sale.paid, 45_000_000);
    assert.strictEqual(sale.real, 59_400_000 - 1_200_000 - 45_000_000);
    assert.strictEqual(sale.finder, 'SNIPER');
    assert.strictEqual(sale.tag, 'HYPERION');
    assert.ok(Math.abs(sale.held - 7200) <= 2, String(sale.held));
    assert.strictEqual(again.items.length, 0);
    assert.strictEqual(ledger(folder).items.length, 0);             // forgotten on disk as well
    assert.strictEqual(again.sold({ name: 'Hyperion', price: 60_000_000 }), null);     // and not counted twice
    assert.deepStrictEqual(fs.readdirSync(folder), ['ledger-Tester.json']);
});

test('listing the same item again adds a fee and keeps what it cost', () => {
    const book = ledger();
    book.listed({ uuid: HYPERION, name: 'Hyperion', price: 5_000_000, paid: 3_000_000, finder: 'USER', bought: 1000 });
    const expired = book.unlisted(HYPERION);
    assert.deepStrictEqual([expired.price, expired.listed, expired.paid], [null, null, 3_000_000]);
    assert.strictEqual(book.sold({ uuid: HYPERION, name: 'Hyperion', price: 5_000_000 }), null);      // not on the auction house: cannot have sold
    // listed again, cheaper; whoever lists it claims another cost, which is ignored
    const entry = book.listed({ uuid: HYPERION, name: 'Hyperion', price: 4_800_000, paid: 1, finder: 'SOMEONE_ELSE' });
    assert.strictEqual(book.items.length, 1);
    assert.deepStrictEqual([entry.paid, entry.finder, entry.fees, entry.price], [3_000_000, 'USER', 50_000 + 48_000, 4_800_000]);
    const sale = book.sold({ uuid: HYPERION, price: 4_800_000 });
    assert.strictEqual(sale.real, 4_752_000 - 98_000 - 3_000_000);
    assert.strictEqual(book.unlisted(HYPERION), null);
    assert.strictEqual(book.unlisted('not-an-id'), null);
});

test('which listed item a sale belongs to', () => {
    const book = ledger();
    const now = Date.now();
    book.listed({ uuid: HYPERION, name: 'Hyperion', price: 1000, paid: 500 }, now - 3 * HOUR);
    book.listed({ uuid: TERMINATOR, name: 'Hyperion', price: 1000, paid: 700 }, now - 5 * HOUR);     // same name and price, listed earlier
    book.listed({ uuid: AXE, name: 'Treecapitator', price: 2000, paid: 900 }, now - HOUR);
    assert.strictEqual(book.sold({ name: 'Hyperion', price: 999 }), null);                            // another price: none of them
    assert.strictEqual(book.sold({ name: 'Hyperion', price: 1000 }).uuid, TERMINATOR);                // the one listed longest
    assert.strictEqual(book.sold({ uuid: AXE, name: 'whatever the menu calls it', price: 1900 }).uuid, AXE);   // an id beats everything
    // names that differ in a way nobody foresaw: one listed item at that price is enough
    assert.strictEqual(book.sold({ name: 'Hyperion ⚚', price: 1000 }).uuid, HYPERION);
    assert.strictEqual(book.items.length, 0);
    // but not when two are listed for it
    book.listed({ uuid: HYPERION, name: 'A', price: 1000, paid: 1 });
    book.listed({ uuid: TERMINATOR, name: 'B', price: 1000, paid: 1 });
    assert.strictEqual(book.sold({ name: 'C', price: 1000 }), null);
    assert.strictEqual(book.items.length, 2);
    for (const nothing of [null, {}, { price: 'x' }, { name: 'A' }, { name: 'A', price: 0 }, { name: 'A', price: -1000 }]) {
        assert.strictEqual(book.sold(nothing), null);
    }
});

test('items without an id of their own are separate lines', () => {
    const book = ledger();
    book.listed({ uuid: 'ENCHANTED_PAPER', name: 'Enchanted Paper', tag: 'ENCHANTED_PAPER', price: 5000, paid: 3000 });
    book.listed({ uuid: 'ENCHANTED_PAPER', name: 'Enchanted Paper', tag: 'ENCHANTED_PAPER', price: 6000, paid: 4000 });
    assert.strictEqual(book.items.length, 2);
    assert.deepStrictEqual(book.items.map((entry) => entry.uuid), ['', '']);
    assert.strictEqual(book.find('ENCHANTED_PAPER'), null);
    assert.strictEqual(book.sold({ uuid: 'ENCHANTED_PAPER', name: 'Enchanted Paper', price: 6000 }).paid, 4000);
    assert.strictEqual(book.items.length, 1);
    // and a listing without a price is not a listing
    for (const nothing of [null, {}, { uuid: HYPERION }, { uuid: HYPERION, price: 0 }, { uuid: HYPERION, price: 'lots' }]) {
        assert.strictEqual(book.listed(nothing), null);
    }
    assert.strictEqual(book.items.length, 1);
});

test('items that wait for a buyer too long', () => {
    const book = ledger();
    const now = Date.now();
    book.listed({ uuid: HYPERION, name: 'Old', price: 1000, paid: 500 }, now - 30 * HOUR);
    book.listed({ uuid: TERMINATOR, name: 'Older', price: 1000, paid: 500 }, now - 50 * HOUR);
    book.listed({ uuid: AXE, name: 'Fresh', price: 1000, paid: 500 }, now - HOUR);
    book.listed({ uuid: 'NO_ID', name: 'No id', price: 1000, paid: 500 }, now - 90 * HOUR);
    assert.deepStrictEqual(book.due(24 * HOUR, 3, now).map((entry) => entry.name), ['older', 'old']);
    book.find(TERMINATOR).cuts = 3;
    assert.deepStrictEqual(book.due(24 * HOUR, 3, now).map((entry) => entry.name), ['old']);
    book.unlisted(HYPERION);
    assert.deepStrictEqual(book.due(24 * HOUR, 3, now), []);
});

test('the next, lower price of an auction that does not sell', () => {
    const settings = { percent: 3, maxCuts: 3, allowLoss: false };
    const entry = { price: 2_000_000, paid: 1_000_000, fees: 20_000, cuts: 0 };
    assert.deepStrictEqual(planCut(entry, settings), { price: 1_940_000 });
    // prices are rounded the way TPM rounds what it lists, but never back up to where they were
    assert.deepStrictEqual(planCut(entry, settings, (price) => Math.round(price / 100_000) * 100_000), { price: 1_900_000 });
    assert.deepStrictEqual(planCut(entry, settings, () => 2_000_000), { price: 1_940_000 });
    assert.deepStrictEqual(planCut(entry, settings, () => NaN), { price: 1_940_000 });
    // a limit on how often
    assert.match(planCut({ ...entry, cuts: 3 }, settings).skip, /already cut 3 times/);
    assert.match(planCut({ ...entry, cuts: 1 }, { ...settings, maxCuts: 1 }).skip, /already cut 1 time$/);
    assert.deepStrictEqual(planCut({ ...entry, cuts: 7 }, { ...settings, maxCuts: Infinity }), { price: 1_940_000 });
    // never to a price that loses coins, unless that is allowed
    const tight = { price: 1_050_000, paid: 1_000_000, fees: 10_500, cuts: 0 };
    const refused = planCut(tight, settings);
    assert.match(refused.skip, /at 1,018,500 coins it would lose 12,370 coins/);
    assert.strictEqual(refused.price, undefined);
    assert.strictEqual(refused.floor, breakEven(tight));
    // the lowest price that still loses nothing lies between the refused one and the present one
    assert.strictEqual(refused.floor, 1_031_122);
    assert.ok(refused.floor > 1_018_500 && refused.floor < tight.price);
    assert.deepStrictEqual(planCut(tight, { ...settings, allowLoss: true }), { price: 1_018_500 });
    // and never when nobody knows what it cost
    assert.strictEqual(planCut({ ...entry, paid: null }, settings).skip, 'what it cost is not known');
    assert.deepStrictEqual(planCut({ ...entry, paid: null }, { ...settings, allowLoss: true }), { price: 1_940_000 });
    // TPM lists nothing below 500 coins
    assert.strictEqual(planCut({ price: 510, paid: 100, fees: 5, cuts: 0 }, settings).skip, 'it would be cheaper than 500 coins');
    for (const percent of [0, -3, 51, 'x', null, undefined]) {
        assert.strictEqual(planCut(entry, { ...settings, percent: percent }).skip, 'the cut is not between 0 and 50 percent', String(percent));
    }
    for (const nothing of [null, undefined, { price: null, cuts: 0 }, { cuts: 0 }]) {
        assert.strictEqual(planCut(nothing, settings).skip, 'it is not listed');
    }
});

test('a cut is written down', () => {
    const book = ledger();
    book.listed({ uuid: HYPERION, name: '§6Heroic Hyperion', price: 2_000_000, paid: 1_000_000 });
    assert.strictEqual(book.find(HYPERION).title, 'Heroic Hyperion');
    const entry = book.cut(HYPERION);
    assert.deepStrictEqual([entry.cuts, entry.price, entry.listed, entry.paid, entry.fees], [1, null, null, 1_000_000, 20_000]);
    // listed again cheaper: another fee, the same cost, and the cut is remembered
    const again = book.listed({ uuid: HYPERION, name: 'Hyperion', price: 1_940_000 });
    assert.deepStrictEqual([again.cuts, again.price, again.fees, again.paid, again.title], [1, 1_940_000, 20_000 + 19_400, 1_000_000, 'Heroic Hyperion']);
    assert.strictEqual(book.sold({ uuid: HYPERION, price: 1_940_000 }).cuts, 1);
    assert.strictEqual(book.cut(HYPERION), null);
    assert.strictEqual(book.cut('nothing'), null);
});

test('old lines are dropped and a broken file is no reason to stop', () => {
    const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'ledger-'));
    const file = path.join(folder, 'ledger-Tester.json');
    const good = { uuid: HYPERION, name: 'hyperion', title: 'Hyperion', tag: 'HYPERION', paid: 500, finder: 'USER', bought: 1, fees: 10, price: 1000, listed: Date.now(), cuts: 1 };
    for (const content of ['', '{', '[]', 'null', JSON.stringify({ v: 2, items: [good] }), JSON.stringify({ v: 1, items: 'none' })]) {
        fs.writeFileSync(file, content);
        assert.deepStrictEqual(ledger(folder).items, [], content);
    }
    fs.writeFileSync(file, JSON.stringify({ v: 1, items: [good, null, 'text', { uuid: 5 }, { ...good, uuid: '../../etc', fees: 'x' }, { ...good, uuid: 'not an id', paid: -5, cuts: 'many' }] }));
    const book = ledger(folder);
    assert.strictEqual(book.items.length, 2);
    assert.deepStrictEqual(book.items[0], good);
    assert.deepStrictEqual([book.items[1].uuid, book.items[1].paid, book.items[1].cuts], ['', null, 0]);
    // forty-five days without a buyer: no longer worth remembering
    book.items[0].listed = Date.now() - 46 * 86400 * 1000;
    book.trim();
    assert.strictEqual(book.items.length, 1);
    // a folder that cannot be written to is not worth a crash either
    const nowhere = new Ledger('Tester', { folder: path.join(file, 'not-a-folder') });
    assert.ok(nowhere.listed({ uuid: HYPERION, name: 'x', price: 1000 }));
});

const LINE = /^Flip (bought|sold|collected)((?: [a-z]{1,12}=[A-Za-z0-9_:.%-]{1,200}){1,12})$/;      // what nijasc-tpm reads (stats.py)

test('the line TPM prints for a flip', () => {
    const auction = '0123456789abcdef0123456789abcdef';
    assert.strictEqual(flipText('bought', { tag: 'HYPERION', auction: '01234567-89ab-cdef-0123-456789abcdef', price: '900', target: 1200, profit: 250 }),
        `Flip bought tag=HYPERION auction=${auction} price=900 target=1200 profit=250`);
    assert.strictEqual(flipText('sold', { tag: 'HYPERION', auction: auction, price: 1200, profit: undefined, paid: 900, real: -36.4, held: 5400, cuts: 0, finder: 'SNIPER_MEDIAN' }),
        `Flip sold tag=HYPERION auction=${auction} price=1200 paid=900 real=-36 held=5400 cuts=0 finder=SNIPER_MEDIAN`);
    assert.strictEqual(flipText('collected', { name: "Heroic Hyperion ✪ (it's new!)", tag: 'HYPERION', price: 1200, paid: 900, real: 288, held: null }),
        'Flip collected name=Heroic%20Hyperion%20%E2%9C%AA%20%28it%27s%20new%21%29 tag=HYPERION price=1200 paid=900 real=288');
    // nothing unclean is written, and a line with nothing to say is not written at all
    assert.strictEqual(flipText('sold', { tag: 'hyperion', auction: 'xyz', price: 'lots', finder: 'two words', name: '   ' }), null);
    assert.strictEqual(flipText('sold', { tag: 'A B', price: 5, real: NaN, paid: '', held: null, finder: 'x'.repeat(25) }), 'Flip sold price=5');
    for (const text of [flipText('bought', { tag: 'PET_ENDER_DRAGON', price: 1 }), flipText('sold', { price: 2, real: -5, finder: 'CraftCost' }),
        flipText('collected', { name: 'A § weird ~ name * with (everything)', price: 3 })]) {
        assert.match(text, LINE);
    }
});

test('a sale is reported once, with what is known about it', () => {
    const book = ledger();
    book.listed({ uuid: HYPERION, name: 'Hyperion', tag: 'HYPERION', price: 1200, paid: 900, finder: 'USER', bought: Date.now() - HOUR });
    book.listed({ uuid: AXE, name: 'Treecapitator', tag: 'TREECAPITATOR_AXE', price: 5000, paid: 4000 });
    const handler = { ledger: book };
    const report = MessageHandler.prototype.reportSale;
    // sold while the bot was away, found by its id when the coins were collected
    const late = report.call(handler, 'collected', '§5Treecapitator', 5000, '', null, AXE);
    assert.deepStrictEqual([late.paid, late.real], [4000, 5000 - 50 - 4000]);
    assert.strictEqual(report.call(handler, 'collected', '§5Treecapitator', 5000, '', null, AXE), null);     // collected again: not a second sale
    // a sale that chat announced
    const live = report.call(handler, 'sold', '§6Hyperion', 1200, 'viewauction 0123', { itemTag: 'HYPERION', profit: 250 }, null);
    assert.strictEqual(live.real, 1200 - 12 - 900);
    assert.strictEqual(book.items.length, 0);
    // something TPM never listed still gets its line, just without a cost
    assert.strictEqual(report.call(handler, 'sold', 'Something else', 777, '', null, null), null);
    assert.strictEqual(report.call({ ledger: null }, 'sold', 'No ledger', 777, '', null, null), null);
    assert.strictEqual(report.call({ ledger: null }, 'collected', 'No ledger', 777, '', null, AXE), null);
});
