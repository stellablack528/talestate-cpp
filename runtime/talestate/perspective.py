"""One NPC's knowledge projection; no player inventory or global quest context."""

from .memory import witnessed_events
from .quest_feedback import deadline_label
from .story import missed_plan_activity, receipt_parent, remote_delivery_rules


def player_view(room, turn, player_id):
    """Only send facts a connected player may read, even for a full resync."""
    current = turn.view(player_id)
    actions = [{key: row[key] for key in ("id", "name", "intent", "estimated_minutes", "locked_reason")
                if key in row} for row in current["actions"] if row["id"] not in ("sleep", "wait_next_period", "wait_evening")]
    if room.config["roam_mode"] == "party_together" and player_id != room.owner_id:
        for row in actions:
            if row["intent"] == "move":
                row["locked_reason"] = "同行模式由房主带队移动。"
    npcs = [{"id": npc, "name": turn.engine.name(npc), "locked_reason": current["locked_npcs"].get(npc)}
            for npc in turn.engine.present_npcs(include_unavailable=True)]
    # Expose quest titles and public status. Internal descriptions, evidence and reward scripts stay on the host.
    quests = [{key: quest[key] for key in ("id", "title", "status", "deadline", "overdue")}
              for quest in current["quests"] if turn.engine.quest_visible(quest["id"])]
    public_events = [{key: event[key] for key in ("event_id", "type", "minute", "period", "day", "wake_time")
                      if key in event} for event in room.engine.state["events"]
                     if event["type"] in ("slept", "time_period_reached")]
    location = current["location"]
    return {"world_id": current["world_id"], "title": current["title"], "phase": room.phase,
            "revision": room.revision, "started": room.started, "player": current["player"],
            "clock": current["clock"], "location": {key: location[key] for key in ("id", "name", "description")
                                                    if key in location},
            "inventory": [{key: item[key] for key in ("id", "name", "description", "category", "equipped")
                           if key in item} for item in current["inventory"]],
            "npcs": npcs, "quests": quests, "actions": actions, "history": current["history"][-30:],
            "public_events": public_events[-30:],
            "dialogues": {npc: rows[-15:] for npc, rows in turn.dialogues.items()},
            "remaining_minutes": room.remaining(player_id),
            "players": [{"id": key, "name": player["name"], "ready": player["ready"],
                         **({"location": player["location"]} if player["location"] == location["id"] else {})}
                        for key, player in room.players.items()],
            "risk_warning": current["scenario"]["risk_warning"],
            "character_pending": turn.engine.character_pending(),
            "professions": current["scenario"]["character_creation"],
            "prologue": current["scenario"]["prologue"]}


def delivery_recipients(engine, npc_id, context, player_input):
    known = {row["id"] for row in context["visible_people"]}
    npc = context["npc"]
    for event in npc["observations"]:
        known.update(event.get("participants", ()))
        if event["type"] in ("presence", "delivered"):
            known.update(event.get(field) for field in ("entity", "from", "to"))
    mentioned = (player_input, npc["profile"], *(row["text"] for row in npc["notes"]))
    return {key: engine.name(key) for key, entity in engine.entities.items()
            if entity["kind"] == "npc" and key != npc_id
            and (key in known or any(engine.name(key) in text for text in mentioned))}


def survey_locations(engine, context, player_input):
    scene = context["scene"]["id"]
    known = {scene, *(location for location, _ in engine.map.neighbors(scene, engine.open_routes()))}
    npc = context["npc"]
    known.update(event.get("to_location") for event in npc["observations"] if event["type"] == "moved")
    return {key: engine.name(key) for key in engine.locations
            if key in known or engine.name(key) in player_input or engine.name(key) in npc["profile"]}


def role_context(engine, memory, npc_id, events, player_input, *, interaction_state=None):
    remembered = memory.records[npc_id]["observations"]
    current = witnessed_events(engine, npc_id, events, remembered)
    evidence = remembered + current
    quests = []
    new_delivery_updates = {e["quest"]: e for e in current if e["type"] in ("delivery_reported", "delivery_confirmed")}
    known_delivery_updates = {}
    for event in evidence:
        if event["type"] in ("delivery_reported", "delivery_confirmed"):
            known_delivery_updates[event["quest"]] = event
        elif event["type"] == "quest_completed":
            # Pre-report saves already contain the witnessed handover of the generated receipt.
            parent = receipt_parent(engine, engine.state, event["quest"])
            if parent and parent["giver"] == npc_id:
                known_delivery_updates[parent["id"]] = {"type": "delivery_confirmed", "source": "recipient_receipt"}
    delivery_updates = []
    for quest in engine.quests.values():
        key = quest["id"]
        if not engine.quest_visible(key) or engine.state["quests"].get(key) == "expired":
            continue
        completed = any(e["type"] == "quest_completed" and e["quest"] == key for e in evidence)
        failed = any(e["type"] == "quest_failure_disclosed" and e["quest"] == key for e in evidence)
        accepted = any(e["type"] == "quest_accepted" and e["quest"] == key for e in evidence)
        offered = quest.get("giver") == npc_id and not quest.get("hidden_until_active")
        delivery = remote_delivery_rules(engine, quest) if quest.get("giver") == npc_id and not key.startswith("receipt.") else []
        if delivery and quest.get("initial_status", "active") == "active":
            accepted = True
        report = known_delivery_updates.get(key)
        if delivery and report and not failed:
            terms = [quest["title"], *(engine.name(rule["item"]) for rule in delivery)]
            if key in new_delivery_updates or any(term.casefold() in player_input.casefold() for term in terms):
                verified = report["type"] == "delivery_confirmed"
                delivery_updates.append({"id": key, "title": quest["title"], "source": report["source"],
                                         "status": "confirmed_delivered" if verified else "player_claimed_delivery",
                                         "new_this_turn": key in new_delivery_updates})
            continue
        if offered:
            accepting_actions = [a for a in engine.actions.values() if a.get("target") == npc_id and any(
                e["op"] == "activate_quest" and e["quest"] == key for e in a.get("effects", []))]
            if accepting_actions and not any(all(engine.condition(c) for c in a.get("preconditions", []) if c["op"] == "day")
                                            for a in accepting_actions):
                offered = False
        outcome = next((event["result"] for event in reversed(evidence)
                        if event["type"] == "quest_feedback" and event["quest"] == key), None)
        if not (completed or failed or accepted or offered or outcome):
            continue
        if outcome in ("early", "quality", "on_time", "late"):
            completed = True
        status = "failed" if failed else "completed" if completed else "active" if accepted or outcome else "offered"
        quests.append({"id": key, "title": quest["title"], "description": quest.get("description", ""),
                       "known_status": status,
                       "known_feedback": outcome,
                       "giver": quest.get("giver"), "recipient": quest.get("recipient")})
        if status == "active":
            quests[-1]["deadline"] = deadline_label(engine, quest)
            if delivery:
                quests[-1]["delivery_status"] = "awaiting_report"
        elif offered and "deadline_minutes" in quest:
            quests[-1]["minutes_after_accepting"] = quest["deadline_minutes"]
    items = engine.items
    own_items = [{"id": key, "name": items[key]["name"], "description": items[key].get("description", ""),
                  **({"author": engine.name(items[key]["author"])} if "author" in items[key] else {})}
                 for key, owner in engine.state["owners"].items() if owner == npc_id]
    # Names are public. Other people's profiles, author_notes and memories are not.
    at_start = (interaction_state if interaction_state is not None and engine.entities[npc_id].get("schedule")
                else engine.state)
    location = engine.entity_location(npc_id, at_start)
    visible_people = [{"id": key, "name": "来访者" if key == engine.player else entity["name"]} for key, entity in engine.entities.items()
                      if location is not None and engine.entity_location(key, at_start) == location]
    setup = engine.world.get("scenario", {}).get("character_creation", {})
    character = engine.state.get("player_character")
    if character and npc_id in setup.get("known_by", []):
        for person in visible_people:
            if person["id"] == engine.player:
                person.update(name=character["name"], profession=character["profession"])
    context = memory.context(npc_id, player_input)
    activity = missed_plan_activity(engine, npc_id) or (engine.npc_slot(npc_id, at_start) or {}).get("activity")
    if activity:
        context["daily_state"]["activity"] = activity
    clock = engine.clock()
    from .exchange import shop_stock
    return {"player_input": player_input, "npc": context,
            "clock": {key: clock[key] for key in ("day", "label", "night")},
            "scene": {"id": location, "name": engine.name(location),
                      "nearby_places": [engine.name(key) for key, _ in engine.map.neighbors(location, engine.open_routes())]},
            "visible_people": visible_people,
            "own_items": own_items, "known_quests": quests, "delivery_updates": delivery_updates, "witnessed_action": current,
            "own_attributes": dict(engine.state["entities"][npc_id]["attributes"]),
            "shop_stock": shop_stock(engine, npc_id),
            "lessons": [{**row, "price": engine.entities[npc_id]["lessons"][row["id"]]}
                        for row in engine.world.get("spells", []) if row["id"] in engine.entities[npc_id].get("lessons", {})],
            "knowledge_policy": "私聊不共享；玩家自述未经证实；来访不证明来意；仅亲历事件可确认交付。"}
