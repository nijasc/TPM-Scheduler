# Recorded menus

Each `.json` file here is one menu as the server sent it: the title and, for every slot, the
item with its components exactly as they arrived. `../menus.test.js` reads every file and checks
that TPM still reads it the way it did when it was recorded, and that the menus TPM clicks
through have what it looks for.

To add one, on a running bot:

    /nt record /ah          a command that opens the menu
    /nt record              the menu that is open right now
    /nt record on           every menu the bot opens, until "/nt record off"

The files appear in the bot folder under `SavedData/menus/`. Copy the ones you want here.

**Read a recording before you commit it.** The bot's own name is replaced by `Player`, but the
names of other players (sellers, buyers) are part of the lore and stay.

`example-manage-auctions.json` was written by hand to show the format. It is what TPM believes
that menu looks like, which is exactly the kind of belief a real recording replaces.
