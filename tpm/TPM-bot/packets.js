const { error } = require('../logger.js');
const { clickSlot, sendChat } = require('./Compat.js');

let packetsObject = {};

// nijasc-tpm: on Minecraft 1.8 these wrote packets by hand, with an action number that
// had to be counted and confirmed. Current versions have neither (see Compat.js), so
// the same names now go through there.
function makePackets(ign, bot) {
    packetsObject[ign] = {
        sendMessage: function (text) {
            sendChat(bot, text);
        },
        // id is the window to click in: the open one, or the one the server opens next
        // (clicking ahead of it is what "skip" does). itemID was needed on 1.8 only.
        click: function (slot, id, itemID) {
            clickSlot(bot, slot, 0, 0, id);
        },
        bump: function () {
        },
        confirmClick: function (windowID) {
        },
        actionID: 1
    }
}

function getPackets(ign) {
    const packets = packetsObject[ign];
    if (packets) return packets;
    error(`No packets made for ${ign}`);
    return null;
}

module.exports = { getPackets, makePackets };
