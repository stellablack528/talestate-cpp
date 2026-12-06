"""One authority for positions, ownership, tasks, time and committed events."""

from copy import deepcopy
from .quest_feedback import adjust_trust, reward_feedback
from .travel import TravelMap
from .schedule import ACTION_COSTS, INTENT_COSTS, WINDOW_CLOSED, active_slot
from .story import (
    alternatives, change_honor, confirm_receipt, delivery_report_actions, issue_receipt, matches, quest_items,
    record_entrusted_loss, remote_delivery_rules,
    survey_action, survey_record, trusted_topics, use_actions, use_record, visit_actions,
)


class ActionError(ValueError):
    def __init__(self, reason, *, code="ACTION_REJECTED"):
        super().__init__(reason)
        self.rejection = {"rejected": True, "code": code, "reason": reason}


class Engine:
    def __init__(self, definition):
        self.world = definition
        self.locations = {row["id"]: row for row in definition["locations"]}
        self.entities = {row["id"]: row for row in definition["entities"]}
        self.base_items = {row["id"]: row for row in definition["items"]}
        self.actions = {row["id"]: row for row in definition["actions"]}
        self.base_quests = {row["id"]: row for row in definition["quests"]}
        self.player = next(row["id"] for row in definition["entities"] if row["kind"] == "player")
        self.map = TravelMap(definition.get("map", {}))
        self.prologue = definition.get("scenario", {}).get("prologue", [])
        self.prologue_actions = {key for scene in self.prologue for key in scene.get("actions", [])}
        self.state = {
            "turn": 0, "minute": 0, "sequence": 0,
            "entities": {key: {"location": row["location"], "attributes": deepcopy(row.get("attributes", {}))}
                         for key, row in self.entities.items()},
            "owners": {key: row["owner"] for key, row in self.base_items.items() if row["owner"] is not None},
            "quests": {key: row.get("initial_status", "active") for key, row in self.base_quests.items()},
            "events": [], "encountered_npcs": [],
        }
        self._discover(self.state)
        map_data = definition.get("map", {})
        if "vehicle_start" in map_data:
            self.state["vehicle_location"] = map_data["vehicle_start"]
        scenario = definition.get("scenario", {})
        self.character_stats = scenario.get("character_stats", [])
        attributes = self.state["entities"][self.player]["attributes"]
        for row in self.character_stats:
            attributes.setdefault(row["id"], row["default"])
        legacy_stats = "character_stats" not in scenario and scenario.get("show_stats", True)
        defaults = {"health": 100, "max_health": 100, "honor": 0}
        if legacy_stats or definition.get("encounters") or any(row.get("slot") for row in self.base_items.values()):
            defaults.update(attack=5, defense=5)
        if legacy_stats or definition.get("spells"):
            defaults.update(mana=50, max_mana=50, magic_attack=8)
        for key, value in defaults.items():
            attributes.setdefault(key, value)
        from .combat import reset_enemies
        reset_enemies(self, self.state, 1)
        self.state["equipment"] = {}
        self.state["learned_spells"] = []

    @property
    def items(self):
        return {**self.base_items, **self.state.get("generated_items", {})}

    @property
    def quests(self):
        return {**self.base_quests, **self.state.get("generated_quests", {})}

    def quest_visible(self, quest_id):
        audience = self.state.get("private_quests", {}).get(quest_id)
        return audience is None or audience == self.player

    def name(self, entity):
        if entity == self.player and "player_character" in self.state:
            return self.state["player_character"]["name"]
        return self.entities.get(entity, self.items.get(entity, self.locations.get(entity, {}))).get("name", entity)

    def character_pending(self):
        return bool(self.world.get("scenario", {}).get("character_creation") and "player_character" not in self.state)

    def prologue_scene(self):
        step = self.state.get("prologue_step", len(self.prologue))
        return self.prologue[step] if 0 <= step < len(self.prologue) else None

    def location_description(self, location, state=None):
        row = self.locations[location]
        for variant in row.get("descriptions", []):
            if all(self.condition(rule, state) for rule in variant.get("conditions", [])):
                return variant["text"]
        return row.get("description", "")

    def condition(self, rule, state=None, *, scheduled=True):
        from .constraints import condition_met
        state = self.state if state is None else state
        if scheduled and rule["op"] == "at" and self.entities[rule["entity"]].get("schedule"):
            return self.entity_location(rule["entity"], state) == rule["location"]
        return condition_met(self.world, state, rule)

    def started(self):
        action = self.world.get("scenario", {}).get("begin_action")
        return not action or any(event.get("action") == action and (
            not getattr(self, "shared_phase", False) or event.get("player_id") == self.player)
            for event in self.state["events"])

    def ended(self):
        attribute = self.world.get("scenario", {}).get("ending_attribute")
        return bool(attribute and self.state["entities"][self.player]["attributes"].get(attribute, 0))

    def open_routes(self):
        return [route for route in self.map.routes
                if all(self.condition(rule) for rule in route.get("conditions", []))]

    def curfew(self):
        return bool(self.world.get("clock") and self.world["clock"].get("curfew", True))

    def time_at(self, elapsed):
        settings = self.world.get("clock", {})
        absolute = settings.get("start_minute", 480) + elapsed
        minute = absolute % 1440
        night_at = settings.get("night_minute", 1200)
        night = minute >= night_at or minute < settings.get("start_minute", 480)
        period = "night" if night else "afternoon" if minute >= self.afternoon_minute() else "morning"
        label = f"{minute // 60:02d}:{minute % 60:02d}"
        dusk = period == "afternoon" and minute >= max(self.afternoon_minute(), night_at - 120)
        name = "黄昏" if dusk else {"night": "夜间", "afternoon": "下午", "morning": "上午"}[period]
        return {"day": absolute // 1440 + 1, "label": label, "period": period, "night": night,
                "day_fraction": minute / 1440, "period_label": name, "minute_of_day": minute}

    def clock(self):
        settings = self.world.get("clock", {})
        current = self.time_at(self.state["minute"])
        home = settings.get("home", "")
        location = self.state["entities"][self.player]["location"]
        at_home = location == home
        distance_home = self.map.distance(location, home, self.open_routes()) if home else 0
        return {**current, "home": home,
                "at_home": at_home, "curfew": self.curfew(),
                "return_minutes": None if distance_home == float("inf") else self.map.minutes(distance_home)}

    def afternoon_minute(self):
        clock = self.world.get("clock", {})
        start, night = clock.get("start_minute", 480), clock.get("night_minute", 1200)
        return clock.get("afternoon_minute", min(max(720, start + 1), night))

    def wake_minute(self, elapsed):
        return (elapsed // 1440 + 1) * 1440

    def action_cost(self, category, suggested=None):
        minimum, default, maximum = ACTION_COSTS[category]
        settings = self.world.get("clock", {}).get("action_costs", {}).get(category, {})
        minimum, default, maximum = (settings.get(key, fallback) for key, fallback in
                                     zip(("min", "default", "max"), (minimum, default, maximum)))
        return max(minimum, min(maximum, suggested)) if type(suggested) is int else default

    def dynamic_costs(self):
        return ("action_costs" in self.world.get("clock", {})
                or any(row.get("schedule") for row in self.entities.values()))

    def action_minutes(self, action):
        if action["intent"] == "sleep":
            return self.wake_minute(self.state["minute"]) - self.state["minute"]
        if "duration_minutes" in action:
            return action["duration_minutes"]
        if action["id"].startswith("combat."):
            return 0 if action["id"].startswith("combat.start.") else 1
        category = INTENT_COSTS.get(action["intent"])
        return self.action_cost(category) if category and self.dynamic_costs() else 0

    def arrival_label(self, minutes):
        start = self.state["minute"]
        arrival = self.time_at(start + minutes)
        day = f"第 {arrival['day']} 天 " if arrival["day"] != self.time_at(start)["day"] else ""
        return day + arrival["period_label"] + " " + arrival["label"]

    def action_preview(self, action, locked_reason=None):
        minutes = self.action_minutes(action)
        return {**action, "estimated_minutes": minutes, "arrival_label": self.arrival_label(minutes),
                "locked_reason": locked_reason}

    def available_actions(self, *, include_locked=True):
        actions = [self.action_preview(action) for action in self._available_actions()]
        if include_locked and self.started() and not (self.ended() or self.character_pending()
                                                       or self.prologue_scene() or self.state.get("combat")):
            actions += [self.action_preview(action, reason) for action in self.actions.values()
                        if action["actor"] == self.player and action["id"] not in self.prologue_actions
                        and (reason := self.action_lock(action))
                        and all(self.condition(rule) for rule in action.get("preconditions", []))]
        return actions

    def _available_actions(self):
        from .combat import actions as combat_actions
        if self.ended() or self.character_pending():
            return []
        if self.state.get("combat"):
            return combat_actions(self)
        from .magic import lessons
        actions = [action for action in self.actions.values()
                if action["actor"] == self.player and
                self.action_target_available(action) and
                all(self.condition(rule) for rule in action.get("preconditions", []))]
        if not self.started():
            begin = self.world["scenario"]["begin_action"]
            return [action for action in actions if action["id"] == begin]
        scene = self.prologue_scene()
        if scene:
            available = {action["id"]: action for action in actions}
            narration = scene.get("narration_only", False)
            return [available[key] for key in scene.get("actions", []) if key in available] + [
                {"id": "prologue.continue", "name": "继续", "intent": "continue", "actor": self.player,
                 "target": self.state["entities"][self.player]["location"], "duration_minutes": 0 if narration else 1,
                 "effects": [{"op": "prologue_continue", **({"narration": scene["text"]} if narration else {})}]}]
        actions = [action for action in actions if action["id"] not in self.prologue_actions]
        actions.extend(visit_actions(self))
        present = self.present_npcs()
        location = self.state["entities"][self.player]["location"]
        actions.extend(delivery_report_actions(self, present))
        for key, quest in self.quests.items():
            giver = quest.get("giver")
            if (self.quest_visible(key) and self.state["quests"][key] == "failed" and giver in present
                    and not self.state.get("disclosed_failures", {}).get(key)):
                actions.append({"id": "disclose." + key, "name": "向" + self.name(giver) + "说明未能完成：" + quest["title"],
                                "intent": "disclose", "actor": self.player, "target": giver, "ai_interaction": True,
                                "duration_minutes": 5, "effects": [{"op": "disclose_failure", "quest": key}]})
        for npc_id in present:
            for topic in trusted_topics(self, npc_id):
                actions.append({"id": f"share.{npc_id}.{topic['id']}", "name": topic["title"],
                                "intent": "share", "actor": self.player, "target": npc_id, "ai_interaction": True,
                                "duration_minutes": 5,
                                "effects": [{"op": "share_trusted_information", "npc": npc_id, "topic": topic["id"]}]})
            for course in lessons(self, npc_id):
                if not course["learned"]:
                    actions.append({"id": "learn." + npc_id + "." + course["id"], "name": "学习" + course["name"],
                        "intent": "learn", "actor": self.player, "target": npc_id, "ai_interaction": True,
                        "duration_minutes": 10})
        for key, quest in self.state.get("generated_quests", {}).items():
            status = self.state["quests"][key]
            if not self.quest_visible(key) or status not in ("available", "active"):
                continue
            if "use_at" in quest:
                actions.extend(use_actions(self, quest, status, location, present))
                continue
            if "survey" in quest:
                action = survey_action(self, quest, status, location, present)
                if action:
                    actions.append(action)
                continue
            item, giver, recipient = quest["complete_when"]["item"], quest["giver"], quest["recipient"]
            target = giver if status == "available" else recipient
            source, destination = (giver, self.player) if status == "available" else (self.player, recipient)
            if self.state["owners"].get(item) != source or target not in present:
                continue
            effects = [{"op": "transfer", "item": item, "from": source, "to": destination}]
            if status == "available":
                effects.append({"op": "activate_quest", "quest": key})
            actions.append({"id": key + (".accept" if status == "available" else ".deliver"),
                "name": quest["title"], "intent": "accept" if status == "available" else "deliver",
                "actor": self.player, "target": target, "ai_interaction": True,
                "item": item, "description": f"将{self.name(item)}交给{self.name(recipient)}。",
                "duration_minutes": 5, "effects": effects})
        clock = self.clock()
        routes = self.open_routes()
        for route in routes:
            endpoints = (route["from"], route["to"])
            if location not in endpoints:
                continue
            destination = endpoints[1] if endpoints[0] == location else endpoints[0]
            if clock["night"] and self.curfew():
                if self.map.distance(destination, clock["home"], routes) >= self.map.distance(location, clock["home"], routes):
                    continue
            for mode, trip in self.map.options(route).items():
                method = self.map.modes[mode]
                if method.get("vehicle") and self.state.get("vehicle_location") != location:
                    continue
                cost = trip.get("cost", 0)
                if cost > self.state["entities"][self.player]["attributes"].get("coins", 0):
                    continue
                effects = [{"op": "move", "entity": self.player, "location": destination, "travel_mode": mode}]
                if cost:
                    effects.append({"op": "add_attribute", "entity": self.player, "attribute": "coins", "amount": -cost})
                actions.append({"id": "travel." + (destination if mode == "walk" else mode + "." + destination),
                                "name": ("前往" if mode == "walk" else method["label"] + "前往") + self.name(destination),
                                "intent": "move", "actor": self.player, "target": destination,
                                "travel_mode": mode, "travel_cost": cost,
                                "distance_km": route["distance_km"], "duration_minutes": trip["minutes"],
                                "effects": effects})
        if self.world.get("clock"):
            if clock["night"] and self.curfew():
                actions = [a for a in actions if a["intent"] == "move" and all(
                    self.map.distance(effect["location"], clock["home"]) < self.map.distance(location, clock["home"])
                    for effect in a.get("effects", []) if effect["op"] == "move")]
                if clock["at_home"]:
                    actions = [{"id": "sleep", "name": "睡到明早", "intent": "sleep", "actor": self.player,
                                "duration_minutes": 0, "effects": [{"op": "sleep"}]}]
            elif clock["night"]:
                actions.append({"id": "wait", "name": "等一小时", "intent": "wait", "actor": self.player,
                                "duration_minutes": 60, "effects": [{"op": "wait", "minutes": 60}]})
                if clock["at_home"]:
                    actions.append({"id": "sleep", "name": "睡到明早", "intent": "sleep", "actor": self.player,
                                    "duration_minutes": 0, "effects": [{"op": "sleep"}]})
            else:
                actions.append({"id": "wait", "name": "休息一小时", "intent": "wait", "actor": self.player,
                                "duration_minutes": 60, "effects": [{"op": "wait", "minutes": 60}]})
                settings = self.world["clock"]
                current = (settings.get("start_minute", 480) + self.state["minute"]) % 1440
                afternoon, night = self.afternoon_minute(), settings.get("night_minute", 1200)
                if clock["period"] == "morning" and afternoon < night:
                    actions.append({"id": "wait_next_period", "name": "等到午后", "intent": "wait_period", "actor": self.player,
                                    "duration_minutes": afternoon - current,
                                    "effects": [{"op": "reach_period", "period": "afternoon"}]})
                elif not clock["at_home"]:
                    actions.append({"id": "wait_next_period", "name": "等到夜幕", "intent": "wait_period", "actor": self.player,
                                    "duration_minutes": night - current,
                                    "effects": [{"op": "reach_period", "period": "night"}]})
                if clock["at_home"]:
                    actions.append({"id": "wait_evening", "name": "消磨时间到晚上", "intent": "wait", "actor": self.player,
                        "duration_minutes": night - current, "effects": [{"op": "wait", "minutes": night - current, "until_evening": True}]})
        return actions + combat_actions(self)

    def npc_slot(self, npc_id, state=None):
        state = self.state if state is None else state
        rules = self.entities[npc_id].get("schedule")
        if not rules or state["entities"][npc_id].get("in_transit"):
            return None
        if any(row["npc"] == npc_id and (row.get("missed_plan") or
                row["status"] in ("open", "attended") and state["minute"] < row["expires"])
               for row in state.get("visits", {}).values()):
            return None
        # Schedule conditions read committed positions to avoid mutually recursive NPC schedules.
        return active_slot(rules, self.time_at(state["minute"])["minute_of_day"],
                           lambda rule: self.condition(rule, state, scheduled=False))

    def entity_location(self, entity_id, state=None):
        state = self.state if state is None else state
        entity = state["entities"][entity_id]
        if entity.get("in_transit"):
            return None
        slot = self.npc_slot(entity_id, state)
        return slot["location_id"] if slot is not None else entity["location"]

    def npc_lock_reason(self, npc_id):
        slot = self.npc_slot(npc_id)
        if (slot is not None and not slot.get("available", True)
                and slot["location_id"] == self.state["entities"][self.player]["location"]):
            return slot.get("unavailable_reason") or WINDOW_CLOSED
        return None

    def action_targets(self, action):
        contact = ("talk", "inquire", "trade", "buy", "deliver", "accept", "learn", "receive", "visit",
                   "share", "disclose", "report", "report_delivery")
        targets = [action.get("target")] if action.get("ai_interaction") or action["intent"] in contact else []
        for effect in action.get("effects", []):
            if effect["op"] == "transfer":
                targets.extend((effect["from"], effect["to"]))
        return [key for key in dict.fromkeys(targets) if self.entities.get(key, {}).get("schedule")]

    def action_lock(self, action):
        return next((reason for npc_id in self.action_targets(action) if (reason := self.npc_lock_reason(npc_id))), None)

    def action_target_available(self, action):
        location = self.state["entities"][self.player]["location"]
        return all(self.entity_location(npc_id) == location and not self.npc_lock_reason(npc_id)
                   for npc_id in self.action_targets(action))

    def present_npcs(self, *, include_unavailable=False):
        if not self.started() or self.ended() or self.state.get("combat"):
            return []
        curfew = self.curfew() and self.time_at(self.state["minute"])["night"]
        location = self.state["entities"][self.player]["location"]
        return [key for key, npc in self.entities.items() if npc["kind"] == "npc"
                and self.entity_location(key) == location
                and (include_unavailable if self.npc_lock_reason(key) else not curfew)]

    def require_npc(self, npc_id):
        if npc_id in self.entities and (reason := self.npc_lock_reason(npc_id)):
            raise ActionError(reason, code="NPC_WINDOW_CLOSED")
        if npc_id not in self.present_npcs():
            raise ActionError("这个人物当前不在场，或天色已晚，需要先回家。", code="NPC_NOT_PRESENT")

    def _event(self, state, events, kind, **data):
        state["sequence"] += 1
        if getattr(self, "shared_phase", False):
            data.setdefault("player_id", self.player)
        event = {"event_id": "event." + str(state["sequence"]), "type": kind,
                 "turn": state["turn"] + 1, "minute": state["minute"], **data}
        events.append(event)
        return event

    def spend_minutes(self, state, minutes):
        key = "_phase_cost" if getattr(self, "shared_phase", False) else "minute"
        state[key] += minutes

    def _effect(self, state, events, effect, action, *, interaction_state=None):
        op = effect["op"]
        if op == "move":
            entity = effect["entity"]
            old = state["entities"][entity]["location"]
            state["entities"][entity]["location"] = effect["location"]
            mode = effect.get("travel_mode") if action.startswith("travel.") else None
            if mode and self.map.modes[mode].get("vehicle"):
                state["vehicle_location"] = effect["location"]
            self._event(state, events, "moved", entity=entity, from_location=old,
                        to_location=effect["location"], action=action,
                        **({"travel_mode": mode} if mode and mode != "walk" else {}))
        elif op == "transfer":
            item, source, destination = effect["item"], effect["from"], effect["to"]
            if state["owners"].get(item) != source:
                raise ActionError("物品已不属于交付者。", code="OWNERSHIP_REQUIRED")
            interaction = state if interaction_state is None else interaction_state
            def position(key):
                return (self.entity_location(key, interaction) if self.entities[key].get("schedule")
                        else state["entities"][key]["location"])
            source_location = position(source)
            if source_location is None or source_location != position(destination):
                raise ActionError("交付双方不在同一地点。", code="LOCATION_REQUIRED")
            state["owners"][item] = destination
            # Evidence is derived here, never accepted from a model's claim.
            self._event(state, events, "delivered", item=item, action=action,
                        **{"from": source, "to": destination})
        elif op == "consume":
            from .magic import consume_effect
            consume_effect(self, state, events, effect["item"], effect["entity"])
            item = effect["item"]
            if effect["entity"] == self.player and any(
                state["quests"][key] == "active" and item in quest_items((quest,))
                and not any(matches(events[-1], rule) for rule in alternatives(quest["complete_when"]))
                for key, quest in self.quests.items()
            ):
                record_entrusted_loss(self, state, events, [item], events[-1])
        elif op == "add_attribute":
            attributes = state["entities"][effect["entity"]]["attributes"]
            key = effect["attribute"]
            value = attributes.get(key, 0) + effect["amount"]
            attributes[key] = value
            self._event(state, events, "attribute_changed", entity=effect["entity"],
                        attribute=key, amount=effect["amount"], value=value, action=action)
        elif op == "activate_quest":
            quest = effect["quest"]
            if state["quests"][quest] != "available":
                raise ActionError("这项委托已经接取。")
            state["quests"][quest] = "active"
            self._event(state, events, "quest_accepted", quest=quest, action=action)
        elif op == "investigate":
            entity, location = effect["entity"], effect["location"]
            if state["entities"][entity]["location"] != location:
                raise ActionError("须在现场调查。")
            proof = {"entity": entity, "location": location, "clue": effect["clue"], "action": action,
                     "title": effect.get("title", self.actions[action].get("name", effect["clue"]))}
            if effect.get("finding"):
                proof["finding"] = effect["finding"]
            if effect.get("npc") in self.present_npcs():
                proof["npc"] = effect["npc"]
            self._event(state, events, "clue_found", **proof)
        elif op == "npc_decision":
            npc = effect["npc"]
            if npc not in self.present_npcs():
                raise ActionError("该人物当前不在场。")
            self._event(state, events, "npc_decided", npc=npc, decision=effect["decision"], action=action)
        elif op == "issue_item":
            item, npc = effect["item"], effect["npc"]
            if item in state["owners"] or npc not in self.present_npcs():
                raise ActionError("这件物品已经签发，或签发人不在场。")
            state["owners"][item] = npc
            self._event(state, events, "item_created", entity=npc, recipient=self.player, item=item, action=action)
            self._effect(state, events, {"op": "transfer", "item": item, "from": npc, "to": self.player},
                         action, interaction_state=interaction_state)
        elif op in ("survey_check", "survey_report"):
            quest = self.quests[effect["quest"]]
            event_type = "survey_checked" if op == "survey_check" else "survey_reported"
            observation = (self.location_description(quest["survey"]["location"], state) if op == "survey_check"
                           else survey_record(self, quest["id"])["observation"])
            self._event(state, events, event_type, quest=quest["id"], npc=quest["giver"], action=action,
                        observation=observation, **quest["survey"])
        elif op in ("use_errand_item", "report_errand_use"):
            quest = self.quests[effect["quest"]]
            key, item = quest["id"], quest["item"]
            if op == "use_errand_item":
                location = quest["use_at"]["location"]
                if state["owners"].get(item) != self.player or state["entities"][self.player]["location"] != location:
                    raise ActionError("需要持有这件道具，并在委托指定的地点使用。")
                del state["owners"][item]
                self._event(state, events, "errand_item_used", quest=key, item=item, action=action,
                            location=location, purpose=quest["use_at"]["purpose"])
            else:
                evidence = use_record(self, key)
                self._event(state, events, "errand_reported", quest=key, npc=quest["giver"], action=action,
                            evidence_id=evidence["event_id"], purpose=evidence["purpose"])
        elif op == "report_delivery":
            key = effect["quest"]
            self._event(state, events, "delivery_reported", quest=key, npc=self.quests[key]["giver"],
                        source="player_verbal", claimed_outcome="delivered", action=action)
        elif op == "disclose_failure":
            from .quest_feedback import feedback
            key = effect["quest"]
            quest = self.quests[key]
            giver = quest["giver"]
            state.setdefault("disclosed_failures", {})[key] = True
            self._event(state, events, "quest_failure_disclosed", quest=key, npc=giver, action=action)
            feedback(self, state, events, quest, giver, "breached")
        elif op == "attend_visit":
            key = effect["visit"]
            row = state["visits"][key]
            row["status"] = "attended"
            self._event(state, events, "appointment_attended", visit=key, npc=row["npc"],
                        location=row["location"], title=row["title"], action=action)
        elif op == "share_trusted_information":
            npc = effect["npc"]
            topic = next(row for row in trusted_topics(self, npc) if row["id"] == effect["topic"])
            state.setdefault("shared_trusted_topics", {})[f"{npc}.{topic['id']}"] = True
            self._event(state, events, "trusted_information_shared", npc=npc, topic=topic["id"],
                        title=topic["title"], information=topic["information"], action=action)
        elif op == "reach_period":
            self._event(state, events, "time_period_reached", period=effect["period"], action=action)
        elif op == "prologue_continue":
            self._event(state, events, "prologue_continued", action=action,
                        **({"narration": effect["narration"]} if "narration" in effect else {}))
        elif op == "wait":
            self._event(state, events, "waited", action=action, minutes=effect.get("minutes", 60),
                        until_evening=effect.get("until_evening", False))
        elif op == "sleep":
            state["minute"] = self.wake_minute(state["minute"])
            day = self.time_at(state["minute"])["day"]
            from .combat import reset_enemies
            reset_enemies(self, state, day)
            attributes = state["entities"][self.player]["attributes"]
            attributes["health"] = attributes.get("max_health", 100)
            if "mana" in attributes:
                attributes["mana"] = attributes.get("max_mana", 50)
            self._event(state, events, "slept", day=day,
                        wake_time=self.time_at(state["minute"])["label"], action=action)
        else:
            raise ActionError("未实现的效果：" + str(op))

    def execute(self, action_id, *, accept_npc_decision=False, risk_confirmed=False):
        if not action_id:
            return []
        if not isinstance(action_id, str):
            raise ActionError("行动编号必须是文本。", code="ACTION_UNAVAILABLE")
        if self.character_pending():
            raise ActionError("请先创建角色。", code="CHARACTER_REQUIRED")
        scene = self.prologue_scene() if self.started() else None
        if scene and action_id != "prologue.continue" and action_id not in scene.get("actions", []):
            raise ActionError("请先完成序章。", code="PROLOGUE_REQUIRED")
        if action_id.startswith("learn."):
            from .magic import learn
            _, teacher, spell_id = action_id.split(".", 2)
            return learn(self, teacher, spell_id)
        if action_id.startswith("combat."):
            from .combat import execute
            return execute(self, action_id)
        available = self.available_actions()
        action = next((a for a in available if a["id"] == action_id), None)
        if action is None or action["actor"] != self.player:
            from .constraints import action_rejection
            code, reason = action_rejection(self, action_id, available)
            raise ActionError(reason, code=code)
        if action["locked_reason"]:
            raise ActionError(action["locked_reason"], code="NPC_WINDOW_CLOSED")
        if action.get("risk_warning") and not risk_confirmed:
            raise ActionError("危险行动需要明确确认。", code="RISK_CONFIRMATION_REQUIRED")
        if not all(self.condition(rule) for rule in action.get("preconditions", [])):
            raise ActionError("当前地点、物品归属或任务进度不满足行动条件。", code="PRECONDITION_FAILED")
        if not accept_npc_decision and any(e["op"] == "npc_decision" for e in action.get("effects", [])):
            raise ActionError("这个决定需要人物本人同意。", code="NPC_DECISION_REQUIRED")
        candidate = deepcopy(self.state)
        events = []
        if action["intent"] != "sleep":
            self.spend_minutes(candidate, action["estimated_minutes"])
        for effect in action.get("effects", []):
            self._effect(candidate, events, effect, action_id, interaction_state=self.state)
        self._complete_quests(candidate, events, interaction_state=self.state)
        visit = next((event for event in events if event["type"] == "appointment_attended"), None)
        if visit and not any(event["type"] == "quest_feedback" and event["npc"] == visit["npc"] for event in events):
            visit["trust_change"] = adjust_trust(self, candidate, visit["npc"], 1)
        if not events:
            return []
        if scene:
            candidate["prologue_step"] += 1
        candidate["turn"] += 1
        candidate["events"].extend(events)
        self._discover(candidate)
        self.state = candidate
        return events

    def _complete_quests(self, candidate, events, *, interaction_state=None):
        evidence = list(events)
        for key, quest in self.quests.items():
            if candidate["quests"][key] != "active":
                continue
            proof = next((event for event in evidence if any(matches(event, rule)
                         for rule in alternatives(quest["complete_when"]))), None)
            if proof is None:
                continue
            candidate["quests"][key] = "completed"
            closing = {"closing": quest["closing"]} if quest.get("closing") and not remote_delivery_rules(self, quest) else {}
            self._event(candidate, events, "quest_completed", quest=key, evidence_id=proof["event_id"], **closing)
            confirm_receipt(self, candidate, events, key, proof)
            if key in candidate.get("generated_quests", {}) or (
                proof["type"] == "delivered" and proof["from"] == self.player and quest.get("giver")
            ):
                change_honor(self, candidate, events, 1, proof)
            reward_feedback(self, candidate, events, quest, proof)
            for reward in quest.get("rewards", []):
                self._effect(candidate, events, reward, proof.get("action", "exchange"),
                             interaction_state=interaction_state)
            if quest.get("return_receipt"):
                issue_receipt(self, candidate, events, quest)

    def say_generated(self, npc_id, text, expression="neutral", advance=True, *, minutes=None, interaction_state=None):
        at_start = self.state if interaction_state is None else interaction_state
        if npc_id not in self.entities or self.entities[npc_id]["kind"] != "npc":
            raise ActionError("现在无法与这个人物交谈。")
        if self.entities[npc_id].get("schedule"):
            if interaction_state is None:
                self.require_npc(npc_id)
            location = self.entity_location(npc_id, at_start)
        else:
            at_start = self.state
            location = self.state["entities"][npc_id]["location"]
        if location != at_start["entities"][self.player]["location"]:
            raise ActionError("现在无法与这个人物交谈。")
        candidate, events = deepcopy(self.state), []
        if advance:
            if minutes is None:
                minutes = (self.action_cost("talk") if self.dynamic_costs()
                           else self.world.get("clock", {}).get("conversation_minutes", 5))
            self.spend_minutes(candidate, minutes)
            candidate["turn"] += 1
        self._event(candidate, events, "dialogue", npc=npc_id, text=text,
                    expression=expression, generated=True)
        # _event normally labels events before the turn counter is committed.
        events[-1]["turn"] = candidate["turn"]
        candidate["events"].extend(events)
        self._discover(candidate)
        self.state = candidate
        return events

    def spend_scene_time(self, minutes):
        candidate, events = deepcopy(self.state), []
        self.spend_minutes(candidate, minutes)
        self._event(candidate, events, "scene_time_spent")
        candidate["turn"] += 1
        candidate["events"].extend(events)
        self._discover(candidate)
        self.state = candidate
        return events

    def _discover(self, state):
        location = state["entities"][self.player]["location"]
        for key, entity in self.entities.items():
            if entity["kind"] == "npc" and self.entity_location(key, state) == location:
                if key not in state["encountered_npcs"]:
                    state["encountered_npcs"].append(key)
