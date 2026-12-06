"""One authoritative world, with disposable per-player turns using Session rules."""

from copy import copy, deepcopy
from pathlib import Path

from .content import content_hash, load_world
from .engine import ActionError, Engine
from .memory import MemoryStore
from .nightly import settle_npcs
from .perspective import player_view
from .provider import Provider
from .room_config import ROOM_DEFAULTS
from .session import Session, normalize_character_name
from .travel import TravelMap


ROOM_FORMAT = "talestate.multiplayer/v1"
PERSONAL_STATE = ("equipment", "learned_spells", "combat", "encountered_npcs",
                  "player_character", "prologue_step", "shared_trusted_topics", "disclosed_failures")
ENTITY_REFERENCES = {"actor", "entity", "from", "to", "target", "owner", "giver", "recipient", "npc", "author"}
TIME_ACTIONS = {"sleep", "wait_next_period", "wait_evening"}


def bind_actor(value, template, player_id):
    """Bind schema references without rewriting authored text or stable IDs."""
    if isinstance(value, dict):
        return {key: player_id if key in ENTITY_REFERENCES and field == template
                else bind_actor(field, template, player_id) for key, field in value.items()}
    if isinstance(value, list):
        return [bind_actor(row, template, player_id) for row in value]
    return value


class ActorTurn(Session):
    """A candidate bound to a single actor, without a single-player save directory."""

    def _persist(self):
        pass

    def save(self, slot="quick"):
        pass

    def prepare_time_jump(self, action_id):
        raise ActionError("全队准备后由房主统一推进时段。", code="READY_REQUIRED")


class RoomSession(Session):
    def __init__(self, world_path, *, owner_name="房主"):
        self.world, self.world_dir = load_world(world_path)
        self.config = {**ROOM_DEFAULTS, **self.world.get("multiplayer", {})}
        if not self.config["enabled"]:
            raise ActionError("该世界仅限单人游玩", code="MULTIPLAYER_DISABLED")
        self.engine = Engine(self.world)
        self.template_id = self.engine.player
        state = self.engine.state
        self.avatar_template = state["entities"].pop(self.template_id)
        self.personal_defaults = {key: state.pop(key) for key in PERSONAL_STATE if key in state}
        self.memory = MemoryStore(self.world, self.world_dir, self.world_dir)
        self.provider = Provider()
        self.session_dir = Path(self.world_dir)
        state["players"] = {}
        state["world_flags"] = deepcopy(self.world.get("world_flags", {}))
        self.next_seat = 1
        self.phase = 0
        self.revision = 0
        self.started = False
        self.owner_id = self.add_player(owner_name)
        state["owners"] = {item: self.owner_id if owner == self.template_id else owner
                           for item, owner in state["owners"].items()}

    @property
    def players(self):
        return self.engine.state["players"]

    def configure(self, base_url, api_key, model):
        self.provider = Provider(base_url.strip(), api_key.strip(), model.strip())

    def add_player(self, name):
        if self.started:
            raise ActionError("本局已开始，请使用原席位重连。", code="ROOM_STARTED")
        if len(self.players) >= self.config["max_players"]:
            raise ActionError("房间已满。", code="ROOM_FULL")
        name = normalize_character_name(name)
        if not 1 <= len(name) <= 24 or not name.isprintable() or any(mark in name for mark in "{}[]"):
            raise ActionError("请输入 1 到 24 个可显示字符作为玩家名字。", code="INVALID_NAME")
        occupied = set(self.engine.entities) | self.players.keys()
        while f"seat_{self.next_seat}" in occupied:
            self.next_seat += 1
        player_id = f"seat_{self.next_seat}"
        self.next_seat += 1
        personal = deepcopy(self.personal_defaults)
        personal["encountered_npcs"] = []
        if self.engine.prologue:
            personal["prologue_step"] = 0
        self.players[player_id] = {"name": name, **deepcopy(self.avatar_template), "personal": personal,
                                   "memory": deepcopy(self.memory.initial_records), "quest_trust": {},
                                   "history": [], "dialogues": {}, "pending_risk": None, "spent": 0, "ready": False}
        return player_id

    def actor_turn(self, player_id, *, provider=None):
        if player_id not in self.players:
            raise ActionError("房间中没有这名玩家。", code="UNKNOWN_PLAYER")
        root = self.engine.state
        actor = deepcopy(self.players[player_id])
        engine = copy(self.engine)
        engine.shared_phase = True
        engine.player = player_id
        engine.entities = {key: bind_actor(row, self.template_id, self.owner_id)
                           for key, row in self.engine.entities.items() if key != self.template_id}
        for key, player in self.players.items():
            engine.entities[key] = {**self.engine.entities[self.template_id], "id": key, "name": player["name"]}
        engine.actions = bind_actor(self.engine.actions, self.template_id, player_id)
        engine.base_quests = bind_actor(self.engine.base_quests, self.template_id, player_id)
        map_definition = self.world.get("map", {})
        routes = [{**route, "conditions": bind_actor(route.get("conditions", []), self.template_id, self.owner_id)}
                  for route in map_definition.get("routes", [])]
        engine.world = {**self.world, "map": {**map_definition, "routes": routes},
                        "night_opportunities": bind_actor(self.world.get("night_opportunities", []),
                                                          self.template_id, self.owner_id)}
        engine.map = TravelMap(engine.world["map"])
        engine.state = deepcopy({key: value for key, value in root.items() if key != "players"})
        engine.state.update(actor["personal"], _phase_cost=0)
        engine.state["_peer_trust"] = {key: deepcopy(player["quest_trust"]) for key, player in self.players.items()
                                       if key != player_id}
        for trust in engine.state["_peer_trust"].values():
            for key, entity in root["entities"].items():
                if "quest_trust" in entity["attributes"]:
                    trust.setdefault(key, entity["attributes"]["quest_trust"])
        for key, player in self.players.items():
            engine.state["entities"][key] = {"location": player["location"], "attributes": deepcopy(player["attributes"])}
        for key, trust in actor["quest_trust"].items():
            engine.state["entities"][key]["attributes"]["quest_trust"] = trust
        engine._discover(engine.state)
        turn = ActorTurn.__new__(ActorTurn)
        turn.engine, turn.world = engine, engine.world
        turn.session_dir = self.session_dir
        turn.memory = copy(self.memory)
        turn.memory.records = actor["memory"]
        turn.provider = provider if provider is not None else Provider()
        turn.history, turn.dialogues = actor["history"], actor["dialogues"]
        turn.pending_risk = actor["pending_risk"]
        turn._tracking_turn, turn.state_diff, turn.action_rejection = False, {}, None
        return turn

    def view(self, player_id=None):
        player_id = player_id or self.owner_id
        return player_view(self, self.actor_turn(player_id), player_id)

    def phase_boundary(self):
        elapsed = self.engine.state["minute"]
        clock = self.engine.time_at(elapsed)
        if clock["period"] == "morning":
            settings = self.world.get("clock", {})
            boundary = min(self.engine.afternoon_minute(), settings.get("night_minute", 1200))
        elif clock["period"] == "afternoon":
            boundary = self.world.get("clock", {}).get("night_minute", 1200)
        else:
            return self.engine.wake_minute(elapsed)
        return elapsed + boundary - clock["minute_of_day"]

    def remaining(self, player_id):
        if self.config["time_sync"] != "action_budget":
            return None
        return max(0, self.phase_boundary() - self.engine.state["minute"] - self.players[player_id]["spent"])

    def start(self, connected):
        if self.started:
            raise ActionError("本局已开始。", code="ROOM_STARTED")
        if len(connected) < max(2, self.config["min_players"]) or connected != self.players.keys():
            raise ActionError("请等所有席位连接，并达到联机开局人数。", code="NOT_ENOUGH_PLAYERS")
        self.started = True

    def require_active(self, player_id):
        if not self.started or self.players[player_id]["ready"]:
            raise ActionError("当前不能行动，请先开局或取消准备。", code="PLAYER_NOT_ACTIVE")

    @staticmethod
    def play(turn, command):
        operation = command["type"]
        if operation == "create_character":
            return turn.create_character(command["name"], command["profession_id"],
                                         command.get("custom_profession", ""), stat_inputs=command.get("stat_inputs"))
        if operation == "risk":
            return turn.resolve_risk(command["confirmed"])
        if operation == "action":
            action_id = command["action_id"]
            if action_id in TIME_ACTIONS:
                raise ActionError("全队准备后由房主统一推进时段。", code="READY_REQUIRED")
            return turn.perform(action_id)
        return turn.take_turn(command["text"], npc_id=command.get("npc_id"))

    def commit(self, turn, player_id, *, share_dialogue=False, advance=False):
        state = turn.engine.state
        if not advance and state["minute"] != self.engine.state["minute"]:
            raise ActionError("全队准备后由房主统一推进时段。", code="READY_REQUIRED")
        count = state.pop("_phase_cost")
        remaining = self.remaining(player_id)
        ending_combat = self.players[player_id]["personal"].get("combat") and not state.get("combat")
        if not advance and remaining is not None and count > remaining and not ending_combat:
            raise ActionError("本时段剩余行动时间不足，可以准备进入下一时段。", code="BUDGET_EXCEEDED")
        players = deepcopy(self.players)
        for key, trust in state.pop("_peer_trust").items():
            players[key]["quest_trust"] = trust
        actor = players[player_id]
        new_location = state["entities"][player_id]["location"]
        created_quests = state.get("generated_quests", {}).keys() - self.engine.state.get("generated_quests", {}).keys()
        if created_quests and not share_dialogue:
            state.setdefault("private_quests", {}).update({key: player_id for key in created_quests})
        if self.config["roam_mode"] == "party_together" and new_location != actor["location"]:
            if player_id != self.owner_id:
                raise ActionError("同行模式由房主带队移动。", code="HOST_MOVES_PARTY")
            if any(player["personal"].get("combat") for player in players.values()):
                raise ActionError("队伍有人仍在战斗，暂时无法移动。", code="PARTY_IN_COMBAT")
            for key in players:
                state["entities"][key]["location"] = new_location
        for key, player in players.items():
            player.update(state["entities"].pop(key))

        actor["personal"] = {key: state.pop(key) for key in PERSONAL_STATE if key in state}
        for key, entity in state["entities"].items():
            saved = self.engine.state["entities"][key]["attributes"]
            attributes = entity["attributes"]
            if "quest_trust" in attributes:
                actor["quest_trust"][key] = attributes["quest_trust"]
            if "quest_trust" in saved:
                attributes["quest_trust"] = saved["quest_trust"]
            else:
                attributes.pop("quest_trust", None)
        actor.update(memory=turn.memory.records, history=turn.history,
                     dialogues=turn.dialogues, pending_risk=turn.pending_risk)
        if share_dialogue:
            completed = {event["event_id"] for event in state["events"][len(self.engine.state["events"]):]
                         if event["type"] == "dialogue"}
            for npc_id, rows in actor["dialogues"].items():
                shared = [row for row in rows if row["event_id"] in completed]
                for key, player in players.items():
                    if key != player_id and player["location"] == new_location and shared:
                        player["dialogues"].setdefault(npc_id, []).extend(deepcopy(shared))
        if not advance:
            actor["spent"] += count
            if remaining is not None and remaining <= count and not actor["personal"].get("combat"):
                actor["ready"] = True
        state["players"] = players
        self.engine.state = state
        self.revision += 1

    def advance_phase(self):
        turn = self.actor_turn(self.owner_id)
        original = turn.engine.clock()
        candidate = deepcopy(turn.engine)
        events = []
        boundary = self.phase_boundary()
        if original["period"] == "night":
            candidate._effect(candidate.state, events, {"op": "sleep"}, "room.sleep")
            for player_id in self.players:
                attrs = candidate.state["entities"][player_id]["attributes"]
                attrs["health"] = attrs.get("max_health", 100)
                if "mana" in attrs:
                    attrs["mana"] = attrs.get("max_mana", 50)
        else:
            candidate.state["minute"] = boundary
            period = candidate.time_at(boundary)["period"]
            candidate._event(candidate.state, events, "time_period_reached", period=period, action="room.advance")
        candidate.state["turn"] += 1
        candidate.state["events"].extend(events)
        result = turn._settle_time_jump(candidate, events, original)
        turn.finish_sleep(result)
        self.commit(turn, self.owner_id, advance=True)
        self.phase += 1
        for key, player in self.players.items():
            player["spent"], player["ready"] = 0, False
            if key != self.owner_id:
                memory = copy(self.memory)
                memory.records = player["memory"]
                projected = self.actor_turn(key).engine
                memory.observe(projected, [event for event in result.events if event.get("player_id") == key], "")
                if original["period"] == "night":
                    settle_npcs(result.engine, memory, original["day"])
                elif result.period == "afternoon":
                    settle_npcs(result.engine, memory, original["day"], afternoon=True)

    def snapshot(self):
        return {"format": ROOM_FORMAT, "world_id": self.world["world_id"], "revision": self.world["revision"],
                "content_hash": content_hash(self.world), "state": deepcopy(self.engine.state),
                "room_revision": self.revision, "phase": self.phase, "started": self.started,
                "owner_id": self.owner_id, "next_seat": self.next_seat}

    def restore_room(self, value):
        if (value.get("format") != ROOM_FORMAT or value.get("world_id") != self.world["world_id"]
                or value.get("content_hash") != content_hash(self.world)):
            raise ValueError("多人存档格式或世界版本不匹配。")
        self.engine.state = deepcopy(value["state"])
        self.phase, self.revision = value["phase"], value["room_revision"]
        self.started, self.owner_id, self.next_seat = value["started"], value["owner_id"], value["next_seat"]
