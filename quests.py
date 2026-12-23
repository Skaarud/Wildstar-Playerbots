"""Quest and interaction commands for the human-led companion."""

from __future__ import annotations

import json
import re
from pathlib import Path

from botlink import BAGS, Bot, flat_distance

Intent = tuple[str, dict]
COMMANDS = frozenset({"quests", "quest", "turnin", "talk", "activate", "itemquest", "where", "sync"})

OBJECTIVES = ("objective0", "objective01", "objective02", "objective03", "objective04", "objective05")
PREVIOUS = ("preq_quest0", "preq_quest01", "preq_quest02")
EXCLUSIONS = tuple(f"questIdExclusionPreq{i}" for i in range(3))
INDICATORS = tuple(f"worldLocationsIdIndicator{i:02}" for i in range(4))
GIVEN = tuple(f"questIdGiven{i:02}" for i in range(25))
RECEIVED = tuple(f"questIdReceive{i:02}" for i in range(25))
USE_SPELLS = tuple(f"spell4IdActivate{i:02}" for i in range(4))
DIRECTIONS = tuple(f"questDirectionEntryId{i:02}" for i in range(16))
MEMBERS = tuple(f"data{i}" for i in range(7))

# Quest2 flags and QuestObjective flags the server reads (BezgelorWorld.Quest.Info).
CONTRACT = 0x80000
SEQUENTIAL, HIDDEN, OPTIONAL = 2, 8, 32
MAX_HELD = 40  # GameFormula 655
FACTIONS = {"exile": 0, "dominion": 1}  # questPlayerFactionEnum; 2 is both

# Objective types by what a character does (priv/semantics/quest_objectives.json).
KILLS, TALKS, USES = (2, 8, 15, 16, 46), (3, 18), (5, 9, 10, 12, 14, 21, 23, 28, 32)
VERBS = {**dict.fromkeys(KILLS, "kill"), **dict.fromkeys(TALKS, "talk to"), **dict.fromkeys(USES, "use"),
         4: "collect from", 17: "go to", 22: "go to"}


def _read(path: Path, key: str, keep=None):
    """A table's rows. With `keep`, only those columns: the big tables then never sit in memory whole."""
    def trim(pairs):
        return {k: v for k, v in pairs if k in keep or k == key}

    try:
        with path.open(encoding="utf-8") as file:
            data = json.load(file, object_pairs_hook=trim if keep else None)
    except (OSError, ValueError):
        return None
    return data.get(key, data) if isinstance(data, dict) else data


def _table(path: Path, key: str, *keep: str, id: str = "ID") -> dict[int, dict]:
    rows = _read(path, key, frozenset((id, *keep)))
    return {row[id]: row for row in rows
            if isinstance(row, dict) and isinstance(row.get(id), int)} if isinstance(rows, list) else {}


def _quest_id(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 32767:
        raise ValueError
    return number


class Quests:
    """Load optional client tables and convert user commands to Bot Link intents."""

    def __init__(self, data_dir: Path, faction: str | None = None):
        self.faction = FACTIONS.get(faction)
        self.definitions = _table(
            data_dir / "quests.json", "quest2", "localizedTextIdTitle", "flags", "preq_level", "preq_flags",
            "questPlayerFactionEnum", "WorldLocation2IdReceiver", *PREVIOUS, *EXCLUSIONS, *OBJECTIVES)
        self.tasks = _table(
            data_dir / "quest_objectives.json", "questobjective", "type", "flags", "data", "count",
            "localizedTextIdFull", "localizedTextIdShort", "targetGroupIdRewardPane", "questDirectionId", *INDICATORS)
        soldiers = _table(data_dir / "PathSoldierActivate.json", "pathsoldieractivate", "soldierActivateModeEnum")
        self.checklists = {i for i, s in soldiers.items() if s.get("soldierActivateModeEnum") in (1, 2)}
        self.groups = _table(data_dir / "TargetGroup.json", "targetgroup", "type", *MEMBERS)
        self.directions = _table(data_dir / "QuestDirection.json", "questdirection", *DIRECTIONS)
        self.entries = _table(data_dir / "QuestDirectionEntry.json", "questdirectionentry", "worldLocation2Id")
        self.locations = {i: (row.get("worldId"), [row.get(f"position{n}", 0.0) for n in range(3)],
                              row.get("worldZoneId"))
                          for i, row in _table(data_dir / "world_locations.json", "worldlocation2", "worldId",
                                               "worldZoneId", "position0", "position1", "position2").items()}

        # Quest2Reward rows with flags are the choices; the server takes the row's ID (0 forfeits the choice).
        self.choices: dict[int, list[int]] = {}
        for i, row in sorted(_table(data_dir / "quest_rewards.json", "quest2reward", "quest2Id", "flags").items()):
            if row.get("flags"):
                self.choices.setdefault(row.get("quest2Id"), []).append(i)

        self.offers: dict[int, tuple[int, ...]] = {}
        self.receives: dict[int, tuple[int, ...]] = {}
        self.usable: dict[int, tuple[float, float]] = {}  # creature -> seconds and metres of its activation
        self.offer_data_loaded = False
        names: dict[int, int] = {}
        columns = frozenset(("ID", "localizedTextIdName", "localizedTextIdActivateSpellText",
                             "activateSpellCastTime", "activateSpellMaxRange", *GIVEN, *RECEIVED, *USE_SPELLS))
        for path in sorted(data_dir.glob("creatures_part*.json")):
            creatures = _read(path, "creature2", columns)
            if not isinstance(creatures, list):
                continue
            self.offer_data_loaded = True
            for creature in creatures:
                if not isinstance(creature, dict) or not isinstance(creature.get("ID"), int):
                    continue
                number = creature["ID"]
                names[number] = creature.get("localizedTextIdName") or 0
                for table, keys in ((self.offers, GIVEN), (self.receives, RECEIVED)):
                    found = tuple(dict.fromkeys(q for key in keys if isinstance(q := creature.get(key), int)
                                                and 1 <= q <= 32767))
                    if found:
                        table[number] = found
                if creature.get("localizedTextIdActivateSpellText") or any(creature.get(k) for k in USE_SPELLS):
                    self.usable[number] = ((creature.get("activateSpellCastTime") or 0) / 1000,
                                           creature.get("activateSpellMaxRange") or 0.0)
        self.receivers: dict[int, list[int]] = {}
        for creature, quests in self.receives.items():
            for quest in quests:
                self.receivers.setdefault(quest, []).append(creature)

        self.names = {
            "creature": names,
            "vitem": {i: row.get("localizedTextIdName") for i, row in
                      _table(data_dir / "virtual_items.json", "virtualitem", "localizedTextIdName").items()},
            "item": {i: row.get("name_text_id") for i, row in
                     _table(data_dir / "items.json", "items", "name_text_id", id="id").items()},
            "zone": {i: row.get("name_text_id") for i, row in
                     _table(data_dir / "zones.json", "zones", "name_text_id", id="id").items()},
        }
        # Half a million texts, of which a tenth are of use here.
        wanted = {str(n) for table in self.names.values() for n in table.values()}
        wanted.update(str(q.get("localizedTextIdTitle")) for q in self.definitions.values())
        wanted.update(str(t.get(k)) for t in self.tasks.values() for k in ("localizedTextIdFull", "localizedTextIdShort"))
        texts = _read(data_dir / "texts.json", "texts")
        self.texts = {k: v for k, v in texts.items() if k in wanted} if isinstance(texts, dict) else {}

    def _label(self, quest_id: int) -> str:
        row = self.definitions.get(quest_id, {})
        name = self.texts.get(str(row.get("localizedTextIdTitle")))
        return f"{quest_id} ({name.strip()})" if isinstance(name, str) and name.strip() else str(quest_id)

    def _name(self, kind: str, number: int, plural: bool = False) -> str:
        text = self.texts.get(str(self.names.get(kind, {}).get(number)))
        if not isinstance(text, str) or not text.strip():
            return f"{'item' if kind == 'vitem' else kind} #{number}"
        many = re.search(r"\{p:([^}]*)\}", text)
        return many[1] if plural and many else re.sub(r"\{[^}]*\}", "", text).strip()

    def _wording(self, task: dict) -> str:
        """An objective's text in plain words: links out, `$m(creature=N)` and its kin by name."""
        text = next((t for k in ("localizedTextIdFull", "localizedTextIdShort")
                     if (t := self.texts.get(str(task.get(k)))) and t.strip()), "Objective")
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\$([a-z]?)(?:\(\s*)?(creature|vitem|item)\s*=\s*(\d+)\s*\)?",
                      lambda m: self._name(m[2].lower(), int(m[3]), m[1].lower() in ("m", "p")), text, flags=re.I)
        return " ".join(text.split())

    def _dynamic(self, task: dict) -> bool:
        return task.get("type") in KILLS and task.get("count", 1) > 1 and not (task.get("flags") or 0) & 512

    def _count(self, task: dict, n: int) -> int:
        # Same units as BezgelorWorld.Quest.Info.dynamic? and checklist?
        kind = task.get("type")
        bits = kind in (10, 13, 14, 18) or (kind in (27, 28) and task.get("data") in self.checklists)
        return n.bit_count() if bits else n

    def _progress(self, task: dict, n: int) -> str:
        if self._dynamic(task):
            return f"{n / 10:.1f}%"
        return f"{self._count(task, n)}/{task.get('count', 1)}"

    def steps(self, bot: Bot, quest_id: int) -> list[tuple[int, dict, int, bool]]:
        """(index, objective row, progress, open) of a held quest. Open: unfinished and not waiting for a step
        before it (QuestLog.can_update?). The server numbers the filled objective columns only."""
        row, held = self.definitions.get(quest_id, {}), bot.quests.get(quest_id, {})
        tasks = [self.tasks[row[key]] for key in OBJECTIVES if row.get(key) in self.tasks]
        steps, earlier_done = [], True
        for index, task in enumerate(tasks):
            n, flags = held.get("objectives", {}).get(str(index), 0), task.get("flags") or 0
            done = self._count(task, n) >= (1000 if self._dynamic(task) else task.get("count", 1))
            steps.append((index, task, n, not done and (earlier_done or not flags & SEQUENTIAL)))
            earlier_done = earlier_done and (done or bool(flags & OPTIONAL))
        return steps

    def members(self, group: int, seen: frozenset = frozenset()) -> set[int]:
        """The creatures of a TargetGroup: types 1 and 9 list creatures, 10 and 11 other groups (Quest.Relations)."""
        row = self.groups.get(group)
        if not row or group in seen:
            return set()
        listed = {row[key] for key in MEMBERS if row.get(key)}
        if row.get("type") in (1, 9):
            return listed
        if row.get("type") in (10, 11):
            return set().union(*(self.members(g, seen | {group}) for g in listed))
        return set()

    def targets(self, task: dict) -> set[int]:
        """The creature ids an objective is about, as ObjectiveRules.matches? reads the columns."""
        kind, data, pane = task.get("type"), task.get("data") or 0, task.get("targetGroupIdRewardPane") or 0
        creature = {data} - {0}
        if kind == 2:
            return creature
        if kind in (3, 9, 12):
            return creature if data and data != pane else creature | self.members(pane)
        if kind in (8, 14, 16, 18, 23):
            return self.members(data)
        if kind == 5:
            return self.members(pane) | (creature if data in self.names["creature"] or not self.members(data)
                                         else self.members(data))
        if kind == 10:
            return self.members(data) or creature or self.members(pane)
        if kind == 15:
            return creature | self.members(data) | self.members(pane)
        if kind == 21:
            return creature
        return self.members(pane) if kind in (4, 28, 32) else set()

    def _place(self, bot: Bot, places: list[int]) -> str:
        """The nearest of these WorldLocation2 rows in words, preferring the bot's own world."""
        found = [self.locations[p] for p in places if p in self.locations]
        if not found:
            return ""
        world, pos, zone = min(found, key=lambda f: (f[0] != bot.world, flat_distance(f[1], bot.pos)))
        named = self._name("zone", zone)
        named = "" if "#" in named else f" ({named})"
        away = f", {flat_distance(pos, bot.pos):.0f} m away" if world == bot.world else ", another world"
        return f" At world {world}{named} x={pos[0]:.0f} y={pos[1]:.0f} z={pos[2]:.0f}{away}."

    def _people(self, bot: Bot, creatures) -> str:
        names = list(dict.fromkeys(self._name("creature", c) for c in sorted(creatures)))
        text = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        seen = bot.nearest(lambda u: u.get("id") in creatures and not u.get("dead"))
        return text + (f", in view {flat_distance(seen['pos'], bot.pos):.0f} m away" if seen else "")

    def _where(self, bot: Bot) -> None:
        if not bot.quests:
            self._status(bot, "No active quests.")
        for quest_id, quest in sorted(bot.quests.items()):
            label = self._label(quest_id)
            if quest.get("state") == "achieved":
                receivers = self.receivers.get(quest_id, ())
                who = f" to {self._people(bot, receivers)}" if receivers else ""
                place = self._place(bot, [self.definitions.get(quest_id, {}).get("WorldLocation2IdReceiver")])
                self._status(bot, f"{label}: ready to turn in{who}.{place}")
                continue
            steps = [s for s in self.steps(bot, quest_id) if s[3]]
            steps = [s for s in steps if not (s[1].get("flags") or 0) & HIDDEN] or steps
            steps.sort(key=lambda s: (s[1].get("flags") or 0) & OPTIONAL)
            if not steps:
                self._status(bot, f"{label}: no objective data for its next step.")
                continue
            _, task, n, _ = steps[0]
            targets = self.targets(task)
            verb = VERBS.get(task.get("type"))
            aim = f" ({verb} {self._people(bot, targets)})" if targets and verb else ""
            places = [task[key] for key in INDICATORS if task.get(key)]
            if not places:
                # The first entry is the destination, the later ones lead there (a probable reading).
                way = self.directions.get(task.get("questDirectionId"), {})
                places = [e.get("worldLocation2Id") for key in DIRECTIONS if (e := self.entries.get(way.get(key)))][:1]
            place = self._place(bot, places) or " No map location in the tables."
            self._status(bot, f"{label}: next {self._progress(task, n)} {self._wording(task)}{aim}.{place}")

    def _sync(self, bot: Bot) -> None:
        held = ", ".join(f"{self._label(q)} {v.get('state')}" for q, v in sorted(bot.quests.items()))
        self._status(bot, f"Holds: {held or 'no quests'}.")
        if not self.offer_data_loaded:
            self._status(bot, "Quest giver data is unavailable.")
            return
        rows = {}
        for unit in bot.units.values():
            for quest_id in self.offers.get(unit.get("id"), ()):
                rows.setdefault(quest_id, unit.get("name") or unit["id"])
        for quest_id, giver in sorted(rows.items()):
            if quest_id not in bot.quests and quest_id not in bot.completed:
                why = self.why_not(bot, quest_id)
                self._status(bot, f"  {giver} offers {self._label(quest_id)}: {why or 'could take it'}")
        if not any(self._available(bot, q) for q in rows):
            self._status(bot, "No quest it could still take from givers in view.")

    def _status(self, bot: Bot, message: str) -> None:
        print(f"{bot.character}: {message}", flush=True)

    def _target(self, bot: Bot) -> tuple[int, dict] | None:
        guid = getattr(bot, "leader_target", None)
        target = bot.units.get(guid)
        if target is None:
            self._status(bot, "Select a target the companion can see.")
            return None
        return guid, target

    def why_not(self, bot: Bot, quest_id: int) -> str | None:
        """Why the tables say the bot cannot take a quest, or None. The server has the last word: it also reads
        Prerequisite rows (`prerequisiteId`), races and classes, which are not checked here."""
        if quest_id in bot.quests:
            return "already held"
        if quest_id in bot.completed:
            return "already done"
        row = self.definitions.get(quest_id, {})
        side = row.get("questPlayerFactionEnum", 2)
        if self.faction is not None and side in (0, 1) and side != self.faction:
            return "for the other faction"
        if (row.get("flags") or 0) & CONTRACT:
            return "a contract"
        if len(bot.quests) >= MAX_HELD:
            return "its quest log is full"
        for key in EXCLUSIONS:
            if (other := row.get(key)) and (other in bot.completed or other in bot.quests):
                return f"excluded by {self._label(other)}"
        previous = [row[key] for key in PREVIOUS if row.get(key)]
        flags = row.get("preq_flags") or 0
        level_met = bot.level >= (row.get("preq_level") or 0)
        completed = (quest in bot.completed for quest in previous)
        previous_met = (any(completed) if flags & 1 else all(completed)) if previous else True
        if (level_met or previous_met) if flags & 2 else (level_met and previous_met):
            return None
        if not level_met:
            return f"needs level {row['preq_level']}"
        return "needs quest " + ", ".join(self._label(q) for q in previous if q not in bot.completed)

    def _available(self, bot: Bot, quest_id: int) -> bool:
        return self.why_not(bot, quest_id) is None

    def rivals(self, quest_ids) -> set[int]:
        """Those of these quests that shut another of them out: taking one is the player's choice."""
        ids = set(quest_ids)
        pairs = {(q, other) for q in ids for key in EXCLUSIONS
                 if (other := self.definitions.get(q, {}).get(key)) in ids and other != q}
        return {q for pair in pairs for q in pair}

    def turn_in(self, bot: Bot, quest_id: int, reward: int | None = None) -> list[Intent]:
        """The turn-in, with the first reward choice (lowest Quest2Reward ID) unless one is named."""
        choices = self.choices.get(quest_id, [])
        note = ""
        if reward is None:
            reward = choices[0] if choices else 0
            if choices:
                note = (f" Taking the first of {len(choices)} reward choices, {reward}"
                        f" (use turnin ID REWARD for another: {', '.join(map(str, choices))}).")
        self._status(bot, f"Requesting turn-in for quest {self._label(quest_id)}.{note}")
        return [("turn_in", {"quest": quest_id, "reward": reward})]

    def _offer(self, bot: Bot) -> list[Intent]:
        target = self._target(bot)
        if target is None:
            return []
        _, unit = target
        if not self.offer_data_loaded:
            self._status(bot, "Quest giver data is unavailable. Use quest ID.")
            return []
        eligible = [
            quest_id for quest_id in self.offers.get(unit.get("id"), ())
            if self._available(bot, quest_id)
        ]
        name = unit.get("name") or "Selected target"
        if len(eligible) == 1:
            return self._accept(bot, eligible[0])
        if eligible:
            choices = ", ".join(self._label(quest_id) for quest_id in eligible)
            self._status(bot, f"{name} has these quest candidates: {choices}. Use quest ID.")
        else:
            self._status(bot, f"No new quest candidates found for {name}. Use quest ID if you know it.")
        return []

    def _accept(self, bot: Bot, quest_id: int, **fields) -> list[Intent]:
        self._status(bot, f"Requesting quest {self._label(quest_id)}.")
        return [("accept_quest", {"quest": quest_id, **fields})]

    def _itemquest(self, bot: Bot, quest_id: int | None) -> list[Intent]:
        eligible = {}
        for item in bot.items:
            starts = item.get("starts_quest")
            at = item.get("at")
            if not starts or not at or len(at) != 2 or at[0] != BAGS:
                continue
            if quest_id is not None and starts != quest_id:
                continue
            if quest_id is None and (starts in bot.quests or starts in bot.completed):
                continue
            eligible.setdefault(starts, at)
        if len(eligible) == 1:
            starts, at = next(iter(eligible.items()))
            return self._accept(bot, starts, at=list(at))
        if eligible:
            choices = ", ".join(self._label(starts) for starts in sorted(eligible))
            self._status(bot, f"Bag quest choices: {choices}. Use itemquest ID.")
        else:
            self._status(bot, "No matching quest starter in the companion's bags.")
        return []

    def command(self, bot: Bot, text: str) -> list[Intent]:
        """Print status and return the intents for a command without sending them."""
        words = text.split()
        if not words:
            return []
        command, *args = words
        command = command.lower()
        if command in {"quests", "talk", "activate", "where", "sync"} and args:
            self._status(bot, f"Usage: {command}")
            return []
        if command == "quests":
            if not bot.quests:
                self._status(bot, "No active quests.")
            for quest_id, quest in sorted(bot.quests.items()):
                progress = ", ".join(
                    f"objective {index} = {value}"
                    for index, value in sorted(quest.get("objectives", {}).items(), key=lambda entry: int(entry[0]))
                )
                detail = f" ({progress})" if progress else ""
                self._status(bot, f"{self._label(quest_id)}: {quest['state']}{detail}")
                for _, task, n, _ in self.steps(bot, quest_id):
                    self._status(bot, f"  {self._progress(task, n)} {self._wording(task)}")
            return []
        if command in {"where", "sync"}:
            (self._where if command == "where" else self._sync)(bot)
            return []
        if command in {"talk", "activate"}:
            target = self._target(bot)
            if target is None:
                return []
            guid, unit = target
            self._status(bot, f"Requesting {command} on {unit.get('name') or guid}.")
            return [("interact" if command == "talk" else "activate", {"target": guid})]
        if command in {"quest", "itemquest", "turnin"}:
            try:
                if command == "turnin":
                    if len(args) not in (1, 2):
                        raise ValueError
                    quest_id = _quest_id(args[0])
                    reward = int(args[1]) if len(args) == 2 else None
                    if reward is not None and not 0 <= reward <= 32767:
                        raise ValueError
                    if bot.quests.get(quest_id, {}).get("state") != "achieved":
                        self._status(bot, f"Quest {self._label(quest_id)} is not ready to turn in.")
                        return []
                    return self.turn_in(bot, quest_id, reward)
                if len(args) > 1:
                    raise ValueError
                quest_id = _quest_id(args[0]) if args else None
            except ValueError:
                usage = "turnin ID [reward]" if command == "turnin" else f"{command} [ID]"
                self._status(bot, f"Usage: {usage}")
                return []
            if command == "itemquest":
                return self._itemquest(bot, quest_id)
            return self._offer(bot) if quest_id is None else self._accept(bot, quest_id)
        return []
