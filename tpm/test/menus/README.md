# Recorded menus

Each `.json` file here is one menu as the server sent it: the title and, for every slot, the
item with its components exactly as they arrived. `../menus.test.js` reads every file and checks
that TPM still reads it the way it did when it was recorded, and that the menus TPM clicks
through have what it looks for.

The easy way is the dashboard: *Console > Screenshots > Menus, for the checks*. One switch has
the bot record every menu it opens for half an hour, and **Download** hands out all of them as
one archive, with the names of other players taken out. Unpack it here.

By hand, on a running bot:

    /nt record /ah          a command that opens the menu
    /nt record              the menu that is open right now
    /nt record on           every menu the bot opens, until "/nt record off"

The files appear in the bot folder under `SavedData/menus/`. Copy the ones you want here.

**Read a recording before you commit it** if you copied it by hand. The bot's own name is
replaced by `Player`, but the names of other players (sellers, buyers) are part of the lore and
stay. The dashboard's download replaces those too, by `Someone`.

`example-manage-auctions.json` was written by hand to show the format. It is what TPM believes
that menu looks like, which is exactly the kind of belief a real recording replaces.
