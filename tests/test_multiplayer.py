"""Run the room protocol over queues, with no actual port or provider."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import IsolatedAsyncioTestCase

from talestate import Session
from talestate.engine import ActionError
from talestate.multiplayer import Client, Host
from talestate.savegame import list_saves, open_multiplayer, save_multiplayer
from tools.world_builder.builder import compile, export, preview, validate


LIGHTHOUSE = Path(__file__).resolve().parents[1] / "worlds" / "lighthouse"


class RoomProtocol(IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def world(self, *, roam_mode="free_roam", time_sync="action_budget"):
        draft = preview()
        draft["definition"]["multiplayer"] = {"enabled": True, "roam_mode": roam_mode, "time_sync": time_sync}
        return export(compile(draft), self.root / "world")["world"]

    async def connect(self, host, *, name="", token=None):
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()

        async def serve():
            try:
                await host.serve(incoming.get, outgoing.put)
            finally:
                await outgoing.put(None)

        server_side = asyncio.create_task(serve())

        async def close():
            await incoming.put(None)
            await asyncio.wait_for(server_side, timeout=5)

        client = Client(incoming.put, outgoing.get, close)
        self.addAsyncCleanup(client.close)
        await client.join(name=name, join_code=host.join_code, token=token)
        return client

    async def request(self, client, operation, **fields):
        result = await client.request(operation, **fields)
        self.assertTrue(result["ok"], result)
        return result

    async def join_players(self, host, count):
        owner = await self.connect(host, token=host.owner_token)
        party = [owner]
        for index in range(1, count):
            party.append(await self.connect(host, name=f"旅人 {index}"))
        await self.request(owner, "start")
        for player in party:
            await self.request(player, "action", action_id="prologue.continue")
        return party

    async def test_legacy_world_disallows_host_and_single_player_saves_remain_compatible(self):
        with self.assertRaisesRegex(ActionError, "该世界仅限单人游玩"):
            Host(LIGHTHOUSE)
        single = Session(LIGHTHOUSE, self.root)
        single.perform("travel.village")
        snapshot = single.snapshot()
        self.assertEqual(Session.open_save(single.session_dir).snapshot(), snapshot)
        self.assertEqual(list_saves(self.root), [single.session_dir])
        draft = preview()
        draft["definition"]["multiplayer"] = {"enabled": True, "min_players": 4, "max_players": 2,
                                              "roam_mode": "invalid", "time_sync": "invalid"}
        self.assertEqual({row["path"] for row in validate(draft["definition"])},
                         {"/multiplayer/max_players", "/multiplayer/roam_mode", "/multiplayer/time_sync"})

    async def test_two_players_roam_and_only_see_their_own_inventory_and_private_dialogue(self):
        host = Host(self.world())
        owner, guest = await self.join_players(host, 2)
        await self.request(guest, "action", action_id="travel.village")
        await self.request(guest, "action", action_id="accept_delivery")
        await self.request(guest, "text", text="这是只告诉阿黛拉的事", npc_id="villager")
        owner_view = await owner.wait_view(lambda view: view["revision"] == host.room.revision)
        guest_view = await guest.wait_view(lambda view: view["revision"] == host.room.revision)
        self.assertEqual(owner_view["location"]["id"], "home")
        self.assertEqual(guest_view["location"]["id"], "village")
        self.assertEqual(owner_view["inventory"], [])
        self.assertEqual([row["id"] for row in guest_view["inventory"]], ["medicine"])
        self.assertNotIn("villager", {row["id"] for row in owner_view["npcs"]})
        self.assertEqual(owner_view["dialogues"], {})
        self.assertEqual(guest_view["dialogues"]["villager"][-1]["player"], "这是只告诉阿黛拉的事")
        self.assertEqual(owner_view["quests"], guest_view["quests"])
        self.assertEqual(owner_view["clock"]["label"], "08:00")
        self.assertLess(guest_view["remaining_minutes"], owner_view["remaining_minutes"])
        await self.request(owner, "action", action_id="travel.village")
        self.assertEqual(owner.view["dialogues"], {})
        await self.request(guest, "text", text="这是同场分享的话", npc_id="villager", share_dialogue=True)
        shared = await owner.wait_view(lambda view: bool(view["dialogues"]))
        self.assertEqual([row["player"] for row in shared["dialogues"]["villager"]], ["这是同场分享的话"])

    async def test_three_players_race_for_unique_property_and_reward_is_paid_once(self):
        host = Host(self.world())
        party = await self.join_players(host, 3)
        for player in party:
            await self.request(player, "action", action_id="travel.village")
        claims = await asyncio.gather(*(player.request("action", action_id="accept_delivery") for player in party))
        self.assertEqual(sum(result["ok"] for result in claims), 1)
        winner = party[next(index for index, result in enumerate(claims) if result["ok"])]
        self.assertEqual(host.room.engine.state["owners"]["medicine"], winner.player_id)
        for player in party:
            await self.request(player, "action", action_id="travel.lighthouse")
        deliveries = await asyncio.gather(*(player.request("action", action_id="deliver_medicine") for player in party))
        self.assertEqual(sum(result["ok"] for result in deliveries), 1)
        self.assertEqual(host.room.engine.state["owners"]["medicine"], "keeper")
        self.assertEqual(host.room.engine.state["quests"]["deliver_medicine"], "completed")
        self.assertEqual(host.room.players[winner.player_id]["attributes"]["coins"], 5)
        self.assertEqual(sum(player["attributes"]["coins"] for player in host.room.players.values()), 5)

    async def test_reconnect_and_request_deduplication_only_commit_one_overnight(self):
        host = Host(self.world(time_sync="vote_advance"))
        owner, guest = await self.join_players(host, 2)
        first = await self.request(guest, "action", request_id="walk", action_id="travel.village")
        for phase in range(2):
            await self.request(owner, "ready", phase=phase, ready=True)
            await self.request(guest, "ready", phase=phase, ready=True)
        self.assertEqual(host.room.phase, 2)
        await guest.close()
        await self.request(owner, "ready", phase=2, request_id="owner-night", ready=True)
        self.assertEqual(host.room.phase, 2)
        resumed = await self.connect(host, token=guest.token)
        replay = await self.request(resumed, "action", request_id="walk", action_id="travel.village")
        self.assertEqual(first, replay)
        committed = await self.request(resumed, "ready", phase=2, request_id="sleep-vote", ready=True)
        self.assertEqual(committed, await self.request(resumed, "ready", phase=2, request_id="sleep-vote", ready=True))
        stale = await owner.request("ready", phase=2, ready=True)
        self.assertEqual(stale["code"], "STALE_PHASE")
        self.assertEqual(host.room.phase, 3)
        self.assertEqual(host.room.engine.time_at(host.room.engine.state["minute"])["day"], 2)
        self.assertEqual(sum(event["type"] == "slept" for event in host.room.engine.state["events"]), 1)
        save_multiplayer(host.room, self.root / "saves" / "room")
        loaded = open_multiplayer(self.root / "saves" / "room")
        self.assertEqual(loaded.snapshot(), host.room.snapshot())
        self.assertEqual(list_saves(self.root), [])

    async def test_party_moves_once_and_only_host_can_lead(self):
        host = Host(self.world(roam_mode="party_together"))
        owner, guest = await self.join_players(host, 2)
        denied = await guest.request("action", action_id="travel.village")
        self.assertEqual(denied["code"], "HOST_MOVES_PARTY")
        await self.request(owner, "action", action_id="travel.village")
        await guest.wait_view(lambda view: view["location"]["id"] == "village")
        self.assertEqual(sum(e["type"] == "moved" for e in host.room.engine.state["events"]), 1)

    async def test_waiting_for_model_does_not_block_other_peers_and_stale_reply_cannot_commit(self):
        host = Host(self.world())
        owner, guest = await self.join_players(host, 2)
        await self.request(owner, "action", action_id="travel.village")
        called, release = Event(), Event()
        loop = asyncio.get_running_loop()
        signal = asyncio.Event()

        class SlowProvider:
            configured = True

            def json_reply(self, instructions, context):
                called.set()
                loop.call_soon_threadsafe(signal.set)
                release.wait(timeout=5)
                return {"text": "这是旧回包。"}

        host.room.provider = SlowProvider()
        pending = asyncio.create_task(owner.request("action", action_id="accept_delivery"))
        try:
            await asyncio.wait_for(signal.wait(), timeout=2)
            self.assertTrue(called.is_set())
            await self.request(guest, "action", action_id="travel.village")
        finally:
            release.set()
        self.assertEqual((await pending)["code"], "STALE_STATE")
        self.assertEqual(host.room.engine.state["owners"]["medicine"], "villager")
        self.assertEqual(host.room.engine.state["quests"]["deliver_medicine"], "available")
        await self.request(owner, "action", action_id="accept_delivery")
        self.assertEqual(host.room.engine.state["owners"]["medicine"], owner.player_id)
