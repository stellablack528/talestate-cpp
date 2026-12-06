"""Runtime-owned evidence, short visits and generated correspondence."""

from collections.abc import Mapping
from math import isfinite
import unicodedata

from .provider import ModelError
from .quest_feedback import REACTIONS, adjust_trust, timing_issues


# Each alternative must name the object that makes it meaningful.
EVIDENCE_KEYS = {
    "delivered": ("item", "from", "to"),
    "combat_won": ("enemy",),
    "spell_learned": ("spell",),
    "clue_found": ("clue",),
    "appointment_attended": ("visit",),
    "npc_decided": ("npc", "decision"),
    "trusted_information_shared": ("npc", "topic"),
}


def alternatives(rule):
    return rule if isinstance(rule, list) else [rule]


def remote_delivery_rules(engine, quest):
    giver = quest.get("giver")
    rules = alternatives(quest["complete_when"])
    if giver not in engine.entities or engine.entities[giver]["kind"] != "npc" or not rules:
        return []
    if all(rule["type"] == "delivered" and rule["from"] == engine.player and rule["to"] != giver
           for rule in rules):
        return rules
    return []


def delivery_report_progress(engine):
    accepted, answered = set(), set()
    for event in engine.state["events"]:
        if event["type"] == "quest_accepted":
            accepted.add(event["quest"])
        elif event["type"] in ("delivery_reported", "delivery_confirmed", "quest_failure_disclosed"):
            answered.add(event["quest"])
        elif event["type"] == "quest_completed":
            parent = receipt_parent(engine, engine.state, event["quest"])
            if parent:
                answered.add(parent["id"])
    return accepted, answered


def delivery_report_actions(engine, present):
    accepted, answered = delivery_report_progress(engine)
    for key, quest in engine.quests.items():
        giver = quest.get("giver")
        if (giver not in present or key in answered or key.startswith("receipt.")
                or (key not in accepted and quest.get("initial_status", "active") != "active")
                or engine.state["quests"][key] == "expired"):
            continue
        rules = remote_delivery_rules(engine, quest)
        if rules:
            yield {"id": "report_delivery." + key, "name": "向" + engine.name(giver) + "口头回报已送到：" + quest["title"],
                   "intent": "report_delivery", "actor": engine.player, "target": giver, "ai_interaction": True,
                   "description": "只转述玩家的说法。所托物件：" + "、".join(
                       f"{engine.name(rule['item'])}（收件人：{engine.name(rule['to'])}）" for rule in rules),
                   "duration_minutes": 5, "effects": [{"op": "report_delivery", "quest": key}]}


def receipt_parent(engine, state, key):
    if not key.startswith("receipt.") or key not in state.get("generated_quests", {}):
        return None
    parent = engine.quests.get(key.removeprefix("receipt."))
    if parent and parent.get("return_receipt") and state["quests"].get(parent["id"]) == "completed":
        return parent
    return None


def confirm_receipt(engine, state, events, key, proof):
    parent = receipt_parent(engine, state, key)
    if parent and proof["type"] == "delivered" and proof["to"] == parent["giver"]:
        engine._event(state, events, "delivery_confirmed", quest=parent["id"], npc=parent["giver"],
                      source="recipient_receipt", evidence_id=proof["event_id"])


def quest_items(quests):
    result = {rule["item"] for quest in quests for rule in alternatives(quest["complete_when"])
              if rule.get("type") == "delivered"}
    result.update(quest["item"] for quest in quests if "use_at" in quest)
    return result


def change_honor(engine, state, events, amount, proof):
    attributes = state["entities"][engine.player]["attributes"]
    before = attributes.get("honor", 0)
    value = max(-100, min(100, before + amount))
    attributes["honor"] = value
    if value != before:
        engine._event(state, events, "honor_changed", amount=value - before, value=value,
                      evidence_id=proof["event_id"])


def record_entrusted_loss(engine, state, events, items, proof):
    previous_losses = {item for event in state["events"] if event["type"] == "entrusted_items_sold"
                       for item in event["items"]}
    previous_losses.update(event["item"] for event in state["events"]
                           if event["type"] == "consumed" and event["entity"] == engine.player)
    losses = previous_losses.union(items)
    for key, quest in engine.quests.items():
        if state["quests"][key] != "active":
            continue
        required = [rule["item"] if rule["type"] == "delivered" else None
                    for rule in alternatives(quest["complete_when"])]
        if "use_at" in quest:
            required = [quest["item"]]
        if any(item in items for item in required) and all(
            item in losses and state["owners"].get(item) != engine.player for item in required
        ):
            state["quests"][key] = "failed"
            engine._event(state, events, "quest_failed", quest=key, evidence_id=proof["event_id"])
    change_honor(engine, state, events, -3, proof)


def valid_match(rule):
    if not isinstance(rule, Mapping):
        return False
    kind = rule.get("type")
    return isinstance(kind, str) and kind in EVIDENCE_KEYS and all(isinstance(rule.get(key), str) and rule[key]
                                         for key in EVIDENCE_KEYS[kind])


def matches(event, rule):
    return all(event.get(key) == value for key, value in rule.items())


def visit_actions(engine):
    state = engine.state
    location = state["entities"][engine.player]["location"]
    return [{"id": "visit." + key, "name": row["title"], "actor": engine.player,
             "target": row["npc"], "intent": "visit", "duration_minutes": 0,
             "effects": [{"op": "attend_visit", "visit": key}]}
            for key, row in state.get("visits", {}).items()
            if row["status"] == "open" and state["minute"] < row["expires"]
            and row["location"] == location and row["npc"] in engine.present_npcs()]


def schedule_visit(engine, opportunity, day):
    state, events = engine.state, []
    npc, location = opportunity["npc"], opportunity["location"]
    key = opportunity["id"]
    old = state["entities"][npc]["location"]
    state.setdefault("visits", {})[key] = {
        "npc": npc, "location": location, "origin": old, "title": opportunity["title"],
        "day": day, "expires": state["minute"] + opportunity["minutes"], "status": "open",
    }
    if old != location:
        engine._effect(state, events, {"op": "move", "entity": npc, "location": location}, "night.visit")
    engine._event(state, events, "visit_scheduled", visit=key, npc=npc, location=location,
                  title=opportunity["title"], day=day)
    for event in events:
        event["turn"] = state["turn"]
    state["events"].extend(events)
    return events


def ready_visits(engine, period, minutes):
    visits = engine.state.get("visits", {})
    routes = engine.open_routes()
    return {row["id"]: row for row in engine.world.get("night_opportunities", [])
            if row.get("period", "morning") == period and row["id"] not in visits
            and not any(visit["npc"] == row["npc"] and (
                visit["status"] in ("open", "attended") or visit.get("missed_plan")) for visit in visits.values())
            and all(engine.condition(rule) for rule in row.get("preconditions", []))
            and engine.map.distance(engine.entity_location(row["npc"]), row["location"], routes)
                <= minutes * engine.map.speed / 60}


def missed_plan_activity(engine, npc_id):
    for visit in engine.state.get("visits", {}).values():
        plan = visit.get("missed_plan")
        if (visit["npc"] == npc_id and plan and plan["stage"] == "working"
                and engine.state["entities"][npc_id]["location"] == plan["location"]):
            return plan["activity"]
    return ""


def _start_missed_plan(engine, row, rule, missed, events):
    npc = row["npc"]
    entity = engine.state["entities"][npc]
    if entity["location"] != row["location"]:
        return
    distance = engine.map.distance(row["location"], rule["location"], engine.open_routes())
    if not isfinite(distance):
        return
    arrives = row["expires"] + engine.map.minutes(distance)
    row["missed_plan"] = {"location": rule["location"], "activity": rule["activity"], "stage": "outbound",
                          "arrives": arrives, "leaves": arrives + rule["minutes"]}
    entity["in_transit"] = True
    engine._event(engine.state, events, "npc_plan_changed", npc=npc, visit=missed["visit"],
                  location=rule["location"], activity=rule["activity"], source_event_id=missed["event_id"],
                  minute=row["expires"])


def _advance_missed_plan(engine, row, events):
    state = engine.state
    npc, plan = row["npc"], row["missed_plan"]
    entity = state["entities"][npc]
    now = state["minute"]
    expected = row["location"] if plan["stage"] == "outbound" else plan["location"]
    if entity["location"] != expected:
        entity.pop("in_transit", None)
        del row["missed_plan"]
        return
    if plan["stage"] == "outbound" and now >= plan["arrives"]:
        entity.pop("in_transit", None)
        engine._effect(state, events, {"op": "move", "entity": npc, "location": plan["location"]}, "visit.changed_plan")
        events[-1]["minute"] = plan["arrives"]
        plan["stage"] = "working"
    if plan["stage"] == "working" and now >= plan["leaves"]:
        distance = engine.map.distance(plan["location"], row["origin"], engine.open_routes())
        if not isfinite(distance):
            plan["return_delayed"] = True
            return
        leaves = now if plan.get("return_delayed") else plan["leaves"]
        plan.update(stage="returning", returns=leaves + engine.map.minutes(distance))
        entity["in_transit"] = True
    if plan["stage"] == "returning" and now >= plan["returns"]:
        entity.pop("in_transit", None)
        if entity["location"] != row["origin"]:
            engine._effect(state, events, {"op": "move", "entity": npc, "location": row["origin"]}, "visit.changed_plan")
            events[-1]["minute"] = plan["returns"]
        del row["missed_plan"]


def expire_visits(engine):
    state, events = engine.state, []
    changes = {row["id"]: row["on_missed"] for row in engine.world.get("night_opportunities", []) if "on_missed" in row}
    for key, row in state.get("visits", {}).items():
        if row["status"] in ("open", "attended") and state["minute"] >= row["expires"]:
            if row["status"] == "open":
                npc = row["npc"]
                style = engine.entities[npc].get("quest_reaction", "balanced")
                missed = engine._event(state, events, "visit_missed", visit=key, npc=npc, title=row["title"],
                                       minute=row["expires"],
                                       trust_change=adjust_trust(engine, state, npc, REACTIONS[style]["overdue"]))
                if key in changes:
                    _start_missed_plan(engine, row, changes[key], missed, events)
            row["status"] = "closed" if row["status"] == "attended" else "missed"
            if (not row.get("missed_plan") and state["entities"][row["npc"]]["location"] == row["location"]
                    and row["origin"] != row["location"]):
                engine._effect(state, events, {"op": "move", "entity": row["npc"], "location": row["origin"]}, "visit.return")
        if row.get("missed_plan"):
            _advance_missed_plan(engine, row, events)
    if events:
        engine._discover(state)
    for event in events:
        event["turn"] = state["turn"]
    state["events"].extend(events)
    return events


def trusted_topics(engine, npc):
    state = engine.state
    shared = state.get("shared_trusted_topics", {})
    trust = state["entities"][npc]["attributes"].get("quest_trust", 0)
    return [row for row in engine.entities[npc].get("trusted_topics", [])
            if f"{npc}.{row['id']}" not in shared and trust >= row["minimum_trust"]
            and all(engine.condition(rule) for rule in row.get("preconditions", []))]


def expire_errands(engine, day):
    state, events = engine.state, []
    for key, quest in state.get("generated_quests", {}).items():
        if state["quests"][key] == "available" and day >= quest.get("expires_day", float("inf")):
            state["quests"][key] = "expired"
            engine._event(state, events, "quest_expired", quest=key, npc=quest["giver"], turn=state["turn"])
    state["events"].extend(events)
    return events


def create_delivery_item(engine, state, events, author, recipient, name, description, kind="letter"):
    event = engine._event(state, events, "item_created", entity=author, recipient=recipient)
    key = kind + "." + event["event_id"]
    event["item"] = key
    state.setdefault("generated_items", {})[key] = {
        "id": key, "name": name, "description": description, "owner": author,
        "author": author, "recipient": recipient, "source_event_id": event["event_id"], "category": "quest"}
    state["owners"][key] = author
    return key


def delivery_duplicate(engine, giver, request):
    if not isinstance(request, dict) or request.get("kind") not in ("letter", "parcel"):
        return False
    name = request.get("name")
    if not isinstance(name, str):
        return False

    def normalized(value):
        return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())

    wanted = normalized(name)
    return bool(wanted) and any(
        quest.get("giver") == giver and engine.state["quests"][key] not in ("failed", "expired")
        and any(rule["to"] == request.get("recipient") and normalized(engine.name(rule["item"])) == wanted
                for rule in remote_delivery_rules(engine, quest))
        for key, quest in engine.quests.items())


def offer_dialogue_quest(engine, giver, request, options, accept, follows=None):
    if not isinstance(request, dict):
        raise ModelError("新委托必须是对象或 null。")
    timing = {field: request[field] for field in ("deadline_minutes", "early_minutes") if field in request}
    for field, message in timing_issues(timing):
        raise ModelError(f"新委托的 {field} {message}。")
    kind = request.get("kind")
    if kind == "survey":
        return offer_survey(engine, giver, request, options["locations"], accept, follows, timing)
    if kind == "use":
        return offer_use(engine, giver, request, options["locations"], accept, follows, timing)
    if kind not in ("letter", "parcel"):
        raise ModelError("新委托类型需要是信件、包裹、实地查看或现场使用。")
    recipient = request.get("recipient")
    if not isinstance(recipient, str) or recipient not in options["recipients"]:
        raise ModelError("新委托的接收人必须是该人物可以指认的 NPC。")
    title = quest_text(request, "title", 80)
    name = quest_text(request, "name", 36)
    description = quest_text(request, "description", 500)
    state = engine.state
    if delivery_duplicate(engine, giver, request):
        raise ModelError("已有相同的送物委托，可以继续原来的对话。")
    events = []
    item = create_delivery_item(engine, state, events, giver, recipient, name, description, kind)
    key = "conversation." + item
    create_errand(state, key, giver, recipient, engine.player, item, title, engine.clock()["day"],
                  receipt=request.get("return_receipt") is True)
    instructions = f"把{name}交给{engine.name(recipient)}。"
    state["generated_quests"][key].update(timing, **errand_details(request, instructions))
    return finish_offer(engine, key, events, accept, follows)


def quest_text(request, field, limit):
    value = request.get(field)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ModelError(f"新委托的 {field} 需要是 1 至 {limit} 字的内容。")
    return value.strip()


def pending_quests(engine, giver):
    return (quest for key, quest in engine.state.get("generated_quests", {}).items()
            if quest["giver"] == giver and engine.state["quests"][key] in ("available", "active"))


def errand_details(request, description):
    return {"description": quest_text(request, "motive", 240) + " " + description
            if "motive" in request else description,
            **({"closing": quest_text(request, "closing", 160)} if "closing" in request else {})}


def offer_survey(engine, giver, request, locations, accept, follows, timing):
    location = request.get("location")
    if not isinstance(location, str) or location not in locations:
        raise ModelError("查看地点必须是当前可指认的真实地点。")
    title = quest_text(request, "title", 80)
    focus = quest_text(request, "focus", 100)
    if any(q.get("survey") == {"location": location, "focus": focus} for q in pending_quests(engine, giver)):
        raise ModelError("这项查看已经有一条未结委托。")
    state, events = engine.state, []
    event = engine._event(state, events, "survey_offered", npc=giver, location=location, focus=focus)
    key = "survey." + event["event_id"]
    event["quest"] = key
    description = f"去{engine.name(location)}查看：{focus}。之后回来告诉{engine.name(giver)}。"
    state.setdefault("generated_quests", {})[key] = {
        "id": key, "title": title, "giver": giver, **errand_details(request, description),
        "survey": {"location": location, "focus": focus}, "initial_status": "available",
        "generated_day": engine.clock()["day"], "complete_when": {"type": "survey_reported", "quest": key},
        "rewards": [], **timing}
    state["quests"][key] = "available"
    return finish_offer(engine, key, events, accept, follows)


def offer_use(engine, giver, request, locations, accept, follows, timing):
    location = request.get("location")
    if not isinstance(location, str) or location not in locations:
        raise ModelError("道具使用地点必须是该人物能指认的真实地点。")
    current = engine.state["entities"][engine.player]["location"]
    if not isfinite(engine.map.distance(current, location)):
        raise ModelError("道具使用地点必须可从此处抵达。")
    name, title = quest_text(request, "name", 36), quest_text(request, "title", 80)
    purpose = quest_text(request, "purpose", 100)
    if any(q.get("use_at") == {"location": location, "purpose": purpose} for q in pending_quests(engine, giver)):
        raise ModelError("已有同一地点和用途的未结委托。")
    state, events = engine.state, []
    item = create_delivery_item(engine, state, events, giver, giver, name,
                                quest_text(request, "description", 500), "tool")
    key = "use_errand." + item
    description = f"在{engine.name(location)}使用{name}：{purpose}。完成后回去找{engine.name(giver)}。"
    state.setdefault("generated_quests", {})[key] = {
        "id": key, "title": title, "giver": giver, "item": item, **errand_details(request, description),
        "use_at": {"location": location, "purpose": purpose}, "initial_status": "available",
        "generated_day": engine.clock()["day"], "complete_when": {"type": "errand_reported", "quest": key},
        "rewards": [], **timing}
    state["quests"][key] = "available"
    return finish_offer(engine, key, events, accept, follows)


def use_record(engine, key):
    return next((event for event in reversed(engine.state["events"])
                 if event["type"] == "errand_item_used" and event["quest"] == key), None)


def use_actions(engine, quest, status, location, present):
    key, giver, item = quest["id"], quest["giver"], quest["item"]
    action = {"actor": engine.player, "duration_minutes": 5, "description": quest["description"],
              "item": item}
    owner = engine.state["owners"].get(item)
    if status == "available" and giver in present and owner == giver:
        return [{**action, "id": key + ".accept", "name": "接下：" + quest["title"],
                 "intent": "accept", "target": giver, "ai_interaction": True,
                 "effects": [{"op": "transfer", "item": item, "from": giver, "to": engine.player},
                             {"op": "activate_quest", "quest": key}]}]
    if status == "active" and use_record(engine, key):
        if giver in present:
            return [{**action, "id": key + ".report", "name": "向" + engine.name(giver) + "汇报用物结果",
                     "intent": "report", "target": giver, "ai_interaction": True,
                     "effects": [{"op": "report_errand_use", "quest": key}]}]
    elif status == "active" and location == quest["use_at"]["location"] and owner == engine.player:
        return [{**action, "id": key + ".use", "name": "使用" + engine.name(item) + "：" + quest["use_at"]["purpose"],
                 "intent": "use", "target": location, "effects": [{"op": "use_errand_item", "quest": key}]}]
    return []


def finish_offer(engine, key, events, accept, follows):
    state = engine.state
    if follows:
        state["generated_quests"][key]["follows"] = follows
        for event in events:
            event["turn"] = state["turn"]
    state["events"].extend(events)
    return events + engine.execute(key + ".accept") if accept else events


def survey_record(engine, key):
    return next((event for event in reversed(engine.state["events"])
                 if event["type"] == "survey_checked" and event["quest"] == key), None)


def survey_action(engine, quest, status, location, present):
    key, giver, survey = quest["id"], quest["giver"], quest["survey"]
    location_id, focus = survey["location"], survey["focus"]
    action = {"actor": engine.player, "duration_minutes": 5, "description": quest["description"]}
    if status == "available" and giver in present:
        return {**action, "id": key + ".accept", "name": "接下：" + quest["title"],
                "intent": "accept", "target": giver, "ai_interaction": True,
                "effects": [{"op": "activate_quest", "quest": key}]}
    if status == "active" and survey_record(engine, key):
        if giver in present:
            return {**action, "id": key + ".report", "name": "向" + engine.name(giver) + "汇报：" + focus,
                    "intent": "report", "target": giver, "ai_interaction": True,
                    "effects": [{"op": "survey_report", "quest": key}]}
    elif status == "active" and location == location_id:
        return {**action, "id": key + ".check", "name": "查看：" + focus, "intent": "investigate", "target": location_id,
                "effects": [{"op": "survey_check", "quest": key}]}
    return None


def create_errand(state, key, giver, recipient, player, item, title, day, receipt=False, expires_day=None):
    state.setdefault("generated_quests", {})[key] = {
        "id": key, "title": title, "description": title, "giver": giver, "recipient": recipient,
        "initial_status": "available", "generated_day": day, "return_receipt": receipt,
        "complete_when": {"type": "delivered", "item": item, "from": player, "to": recipient}, "rewards": []}
    state["quests"][key] = "available"
    if expires_day is not None:
        state["generated_quests"][key]["expires_day"] = expires_day


def issue_receipt(engine, state, events, quest):
    sender, addressee = quest["recipient"], quest["giver"]
    item = create_delivery_item(engine, state, events, sender, addressee, "回执",
                                f"{engine.name(sender)}确认已收到「{quest['title']}」对应的物品。")
    create_errand(state, "receipt." + quest["id"], sender, addressee, engine.player, item,
                  "把回执交给" + engine.name(addressee), engine.clock()["day"])
