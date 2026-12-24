# WildStar companion for a local Bezgelor realm

This package builds a private realm on your PC and runs a Warrior companion, and if you like a Medic beside it, through Bot Link. It uses the official upstream [Bezgelor source](https://github.com/jrimmer/bezgelor/tree/4213475bd62cd7f371ee4fd0b37da30d01798f56). It contains no client files, extracted game data, accounts or credentials.

## What is in here

| Part | Files | State |
| --- | --- | --- |
| Realm setup for Windows + WSL 2 | `*.cmd`, `local.sh`, `windows.sh`, `ubuntu-prereqs.sh`, `toolchain.sh`, `bootstrap.exs`, `realm.exs` | Run end to end on Windows 10 Home; a stock 16042 client logs in |
| Companion program | `companion.py` (leaders, commands, one or more bots), `link.py` (the patched server's additions), `botlink.py` (upstream Bot Link client, unchanged) | Played live with one Warrior: invite, follow, assist, shared kill experience. Several leaders and several bots at once are only unit tested |
| Summon | `regroup.py` | `come`, and coming by itself when left behind. Unit tested; live only as far as the refusal outside a group. Needs the teleport patch |
| Ability bars, shared quests, ready checks, portals | `link.py`, `companion.py` | The bar was set on a live level 3 Medic; the rest is only unit tested. Needs the server patches |
| Following | `trail.py`, `tactics.py` | Walks the path its leader walked. Unit tested; the Warrior's was played briefly |
| Warrior combat | `warrior.py`, `telegraphs.py` | Rotation on its real kinetic energy where the server tells it, Kick interrupts that respect interrupt armor, walking out of telegraphs. Unit tested; only the basic attacks seen live |
| Quests | `quests.py`, `questguide.py` | Manual quest commands plus opt-in `autoquest`, `where`, `sync`. Unit tested; not yet played live |
| Healer | `medic.py` | A Medic that follows, heals the group and interrupts (`--party warrior,medic`). Unit tested; live it has only logged in, set its bar and cast its starting abilities. Its first heals come at level 6, and new bots start at level 3, so until then it only deals damage |
| Server patches | `server-patches/*.patch` | Eight additions to Bezgelor's Bot Link, to apply in order with `git am` on the pinned commit: ability bar, shared quests, teleport to the leader, group members' health and position, class resources and interrupt armor, a fix for how a walking bot looks, ready checks and instance portals. They pass the server's own bot tests. Not applied by the setup scripts. On a live realm the ability bar and the bot's own resources have been checked; the others not yet, and the walking fix has not been seen in a real client. Without the patches the companion works as before and leaves out what needs them |

Run the tests with `python3 -m unittest discover` in this folder (Python 3.10 or newer, standard library only).

Known problem: without the walking patch, to a real client the bot moves in small jumps and without a run animation. That is how the server's bot body sends movement, not something the companion program decides.

## Windows 11 or updated Windows 10, x64

1. Extract the full WildStar 16042 client. Check that the folder contains both Client64 and Patch. Keep the four ClientData and ClientDataEN index/archive files together in Patch. Keep the client on a local disk.
2. Install WSL 2 and Ubuntu 24.04. CPU virtualization (Intel VT-x or AMD-V) must be enabled in the BIOS. The WSL stub that ships with Windows 10 does not know the name Ubuntu-24.04, so install WSL itself first, from an administrator PowerShell window, and restart:

   ```powershell
   wsl --install --no-distribution
   ```

   After the restart, install the distribution, open Ubuntu-24.04 and finish creating its Linux username and password. If you already have this distribution, check that it runs as version 2 with `wsl -l -v`.

   ```powershell
   wsl --install -d Ubuntu-24.04
   ```

3. Double-click **0-Prepare-Ubuntu.cmd** once. It installs the build tools and PostgreSQL 16 inside Ubuntu (as root, no password asked) and creates the database role. Docker is not needed. If you would rather use [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/), start it with Ubuntu-24.04 enabled under Settings → Resources → WSL integration before the first setup and install the packages listed in ubuntu-prereqs.sh, without postgresql-16, yourself. The first setup remembers which database it used.
4. Unzip the companion package into a folder on your PC such as C:\BezCompanion. Use a fresh setup if you already run another Bezgelor server. Double-click **1-Setup.cmd** and paste the full path of WildStar or Patch, for example C:\Games\WildStar. The script downloads the pinned server, Erlang and Elixir, starts the database, extracts local client tables and terrain heights, builds the portal, migrates the database and creates a separate Bot User. First setup can take several minutes. No client data is uploaded. A previous working setup and database are reused.
5. Double-click **2-Server.cmd**. Keep the window open. After the realm starts, give the zones about a minute to load before logging in. Open [local registration](http://127.0.0.1:4000/register). Use a unique game password. Get the verification link in the [local mailbox](http://127.0.0.1:4000/dev/mailbox). Your local account is separate from the public community realm.
6. Open **Play-WildStar.cmd** in a text editor and check that its `cd /d` line names your Client64 folder (it is set to C:\Program Files\Wildstar\Client64). Double-click it and log in with the local account. It is the upstream Bezgelor launcher pointed at 127.0.0.1: it starts the game the way the client requires (a plain `start WildStar64.exe /auth ...` opens the retired 32-bit launcher instead) and sets back file times in Patch that a download changed. With the client under Program Files, run it once as administrator (right-click, Run as administrator) so it may set those times. Choose the Bezgelor realm and make your character. Choose the level 3 Nexus start to meet the Warrior quickly. Both characters need to be on the same faction, in the same world and close together. A character in the tutorial will need to reach Nexus.
7. Double-click **3-Companion.cmd**. Press Enter at the name prompt to let whoever invites the companion lead it, or enter your character's exact full name to accept only that one. Then enter exile or dominion. If you play several characters of that faction, give all their names with commas between: the companion accepts an invitation from any of them and follows whoever leads its group. Run the in-game command `/invite Firstname Lastname` using the name printed by the companion. Leave the [bot] suffix off. You must be the group leader. Wait for “Grouped and in sight” before walking away.

For later sessions repeat steps 5–7 without registering or creating another character (start Docker Desktop first if the setup used Docker). Type `quit` in the companion window to log it out. Close the game, then use Ctrl+C in the server window, twice if necessary. Stop-Database.cmd is only needed with Docker. Stopping keeps your characters. Avoid deleting Docker volumes or the WSL distribution: the database lives inside it.

## Playing together

Use the companion console, a whisper to the bot, or a party message prefixed by buddy such as `buddy stay`. Party messages are visible to group members. Results and quest IDs appear in the console.

| Command | What it does |
|---|---|
| assist | Default. Follow and help against enemies fighting the leader. A Medic also heals. |
| follow / stay | Follow without attacking (a Medic still heals), or stop and wait. |
| nearby | Show visible names, GUIDs and distances. |
| mark NAME / mark GUID | Choose the closest exact name or a specific visible unit. Useful because selecting something in the game may not send the target to Bot Link. |
| unmark / attack | Clear the mark or explicitly attack the marked enemy. |
| talk / activate | Interact with the marked NPC or use the marked object while close. |
| find TITLE | Search extracted quest titles for a word or phrase. |
| quest / quest ID | Request the marked giver's single candidate, list alternatives or request a specific quest. |
| quests / itemquest | Show the bot's own progress or request a quest from an item in its bags. |
| turnin ID / turnin ID REWARD | Request completion of an achieved quest at its receiver. Without REWARD it takes the first reward choice and prints the IDs of the others; 0 takes none. |
| autoquest on / off / status | Off by default. While following out of combat, the bot takes the quests of a giver you stand beside for two seconds, hands in finished ones, and talks to or uses its own objectives within 10 m of you. It leaves quests that exclude each other to you. |
| where | Show the next step of each held quest, its target and its location. |
| sync | List the quests the bot holds and those that givers in view still offer it, to compare with your own log. |
| come | Bring the companion to you by teleport, from any world. The server allows it once in 30 seconds and not in combat; the companion then keeps trying for a minute and a half. Needs the teleport patch from `server-patches`; without it the companion says so. |
| autocome on / off / status | On by default. While following or assisting out of combat, the companion comes by itself when you are in another world, more than 60 m away and out of view, or somewhere it cannot walk. `stay` keeps it where it is. |
| portal | Send the companion through the marked instance portal, normal difficulty unless the group already has an instance. |
| status / loot / revive | Print state, collect eligible nearby loot, or resurrect when dead. |

Without being asked, the companion also puts its class's abilities on its action bar when it logs in or gains a level, answers ready checks, and takes a quest you share with it. With `autoquest on` it leaves shared quests it cannot take.

**Two companions.** Open a command prompt in this folder and run `3-Companion.cmd --party warrior,medic`, then invite both names it prints. A console command or a party message such as `buddy stay` reaches both, a whisper only the one you whisper to, and the class name in front picks one: `medic stay`, or `buddy medic stay` in party chat.

If you gave several leader names or none, a companion leaves its group 30 seconds after its leader has gone offline, so that your other character can invite it.

**Exile example tested in Northern Wilds.** At level 3, walk to Commander Durek together and enter the following one line at a time in the companion console, waiting for the response after each. Your own character accepts the quest separately.

```text
mark Commander Durek
talk
quest 3480
quests
assist
```

Walk up to a quest giver together. Use nearby, mark the giver, talk and issue quest. If there are multiple choices, use quest with the same ID you selected. Fight together in assist mode and check quests. Some interactions and credit are individual. Repeat marks and activations for the companion where needed. Return together, then use turnin with the achieved quest ID. The server validates prerequisites, proximity and rewards.

The bot cannot read your quest log. It uses short straight steps, so slow down on steep terrain, at corners or near obstacles. If the leader disappears it walks to where it last saw them, and comes by teleport if the server can do that. It has no automatic dungeon routing or boss mechanics.

## Troubleshooting

- If WSL cannot find Ubuntu-24.04, check `wsl -l -v` and install the named distribution. Run the launchers from an extracted Windows folder, not the ZIP viewer.
- If the server cannot bind, check ports 4000, 4002, 4510, 5433, 6600, 23115 and 24000. Keep the development server private. Do not forward these ports. The client must run on the same computer, with WSL localhost forwarding enabled.
- If a login times out during server startup, give the zones another minute to load and retry. If you disconnect unexpectedly, wait about 60 seconds before restarting the bot. If its 30-day token expires, stop the server and rerun setup to issue a fresh token for the same dedicated account. Keep the existing token private.
- For a server you already operate, use a Bot User token from Settings → Bot Programs with Bot Link enabled on loopback. Run `python3 companion.py --leader "Name Surname" --faction exile --data /path/to/data` on the server host and enter the token at the prompt. Python 3.10+ suffices. Repeat --leader, or put commas between names, for several characters. Add --party warrior,medic for two companions, and --bot "Bot Name" (once for each class) if more than one matching bot exists.
- To run offline tests, use `python3 -m unittest discover` from this folder. The Python Bot Link library is copied from the upstream revision linked above. This package is provided under the GNU AGPL v3, see LICENSE.
