"""Room authority and a JSON-lines protocol shared by LAN and in-memory peers."""

import asyncio
from copy import deepcopy
import json
from secrets import compare_digest, token_urlsafe
from threading import Lock
from uuid import uuid4

from .engine import ActionError
from .provider import ModelError
from .room_session import RoomSession


PROTOCOL = 1
MAX_FRAME = 1024 * 1024


class ModelReplies:
    """Record synchronous model replies in a worker, then replay them on the host loop."""

    configured = True
    usage = {}

    def __init__(self, provider, replies, lock=None):
        self.provider, self.replies, self.lock = provider, replies, lock
        self.index = 0

    def json_reply(self, instructions, context):
        if self.provider is None:
            if self.index >= len(self.replies):
                raise ActionError("模型回复需要重新生成。", code="STALE_STATE")
            reply = self.replies[self.index]
            self.index += 1
        else:
            try:
                with self.lock:
                    reply = self.provider.json_reply(instructions, context)
            except ModelError as error:
                reply = error
            self.replies.append(deepcopy(reply) if isinstance(reply, dict) else reply)
        if isinstance(reply, ModelError):
            raise reply
        return deepcopy(reply)


def validate_command(message):
    operation = message.get("type")
    required = {"action": ("action_id",), "text": ("text",),
                "create_character": ("name", "profession_id"), "remove": ("seat",)}
    for field in required.get(operation, ()):
        value = message.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 4096:
            raise ActionError("请求缺少有效的文本字段。", code="INVALID_REQUEST")
    if operation == "text" and message.get("npc_id") is not None and not isinstance(message["npc_id"], str):
        raise ActionError("NPC 编号需要文本。", code="INVALID_REQUEST")
    if operation == "create_character" and (
            not isinstance(message.get("custom_profession", ""), str)
            or not isinstance(message.get("stat_inputs", {}), dict)):
        raise ActionError("角色资料格式有误。", code="INVALID_REQUEST")
    if operation in ("ready", "risk"):
        value = message.get("ready") if operation == "ready" else message.get("confirmed")
        if type(value) is not bool or (operation == "ready" and type(message.get("phase")) is not int):
            raise ActionError("准备或确认请求格式有误。", code="INVALID_REQUEST")


def rejection(error):
    if isinstance(error, ActionError):
        return {"ok": False, **error.rejection}
    if isinstance(error, ModelError):
        return {"ok": False, "code": "MODEL_ERROR", "reason": "模型请求未完成，行动未提交。"}
    return {"ok": False, "code": "INVALID_REQUEST", "reason": "请求格式有误。"}


class Host:
    def __init__(self, world):
        self.room = world if isinstance(world, RoomSession) else RoomSession(world)
        self.join_code = token_urlsafe(18)
        self.tokens = {key: token_urlsafe(24) for key in self.room.players}
        self.connections = {}
        self.requests = {}
        self.pending = {}
        self._provider_lock = Lock()

    @property
    def owner_token(self):
        return self.tokens[self.room.owner_id]

    def configure(self, base_url, api_key, model):
        self.room.configure(base_url, api_key, model)

    def _join(self, message, outbox):
        if message.get("type") != "hello" or type(message.get("protocol")) is not int or message["protocol"] != PROTOCOL:
            raise ActionError("联机协议版本不匹配。", code="PROTOCOL_MISMATCH")
        token = message.get("token")
        if token is not None:
            player_id = next((key for key, value in self.tokens.items() if value == token), None)
            if player_id is None:
                raise ActionError("重连凭据无效。", code="INVALID_SEAT")
        else:
            code = message.get("join_code")
            name = message.get("name")
            if not isinstance(code, str) or not compare_digest(code.encode(), self.join_code.encode()):
                raise ActionError("房间邀请码无效。", code="INVALID_INVITE")
            if not isinstance(name, str):
                raise ActionError("请填写玩家名字。", code="INVALID_NAME")
            player_id = self.room.add_player(name)
            self.tokens[player_id] = token_urlsafe(24)
            self.room.revision += 1
        if player_id in self.connections:
            self._send(self.connections[player_id], {"type": "closed", "reason": "该席位已从另一连接恢复。"})
        self.connections[player_id] = outbox
        return player_id

    def _send(self, queue, message):
        if not queue.full():
            queue.put_nowait(message)
            return
        # A slow peer can reconnect and fetch a new view without stalling the authority.
        for player_id, target in list(self.connections.items()):
            if target is queue:
                del self.connections[player_id]
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait({"type": "closed", "reason": "发送队列已满，请重新连接。"})

    def _broadcast(self):
        for player_id, queue in list(self.connections.items()):
            view = self.room.view(player_id)
            for player in view["players"]:
                player["connected"] = player["id"] in self.connections
            self._send(queue, {"type": "view", "view": view})

    def _maybe_advance(self):
        room = self.room
        if (room.started and len(room.players) >= max(2, room.config["min_players"])
                and self.connections.keys() == room.players.keys()
                and all(player["ready"] for player in room.players.values())):
            room.advance_phase()

    def _remove_disconnected(self, seat):
        if seat == self.room.owner_id or seat not in self.room.players or seat in self.connections:
            raise ActionError("只能移除已断线的队员。", code="INVALID_SEAT")
        if self.room.started and len(self.room.players) <= max(2, self.room.config["min_players"]):
            raise ActionError("移除后会低于开局人数，请等待该席位重连。", code="NOT_ENOUGH_PLAYERS")
        room = self.room
        state = room.engine.state
        for item, owner in state["owners"].items():
            if owner == seat:
                state["owners"][item] = room.owner_id
        # Already-issued errand proofs name the original carrier. Rebind the future handover.
        from .room_session import bind_actor
        state["generated_quests"] = bind_actor(state.get("generated_quests", {}), seat, room.owner_id)
        for quest, owner in state.get("private_quests", {}).items():
            if owner == seat:
                state["private_quests"][quest] = room.owner_id
        del room.players[seat]
        del self.tokens[seat]
        room.revision += 1
        self._maybe_advance()

    async def _request(self, player_id, outbox, message):
        room = self.room
        try:
            if self.connections.get(player_id) is not outbox:
                raise ActionError("该连接已失效。", code="STALE_CONNECTION")
            validate_command(message)
            operation = message["type"]
            lines = []
            if operation in ("action", "text", "risk", "create_character"):
                room.require_active(player_id)
                if room.provider.configured and operation != "create_character":
                    version = room.revision
                    replies = []
                    worker = room.actor_turn(player_id, provider=ModelReplies(room.provider, replies, self._provider_lock))
                    try:
                        await asyncio.to_thread(room.play, worker, message)
                    except ValueError:
                        # Interpret a captured rejection on the same authoritative path as a success.
                        pass
                    if room.revision != version or self.connections.get(player_id) is not outbox:
                        raise ActionError("房间状态已变化，请按最新视图重试。", code="STALE_STATE")
                    room.require_active(player_id)
                    turn = room.actor_turn(player_id, provider=ModelReplies(None, replies))
                else:
                    turn = room.actor_turn(player_id)
                lines = room.play(turn, message)
                room.commit(turn, player_id, share_dialogue=message.get("share_dialogue") is True)
                self._maybe_advance()
            elif operation == "ready":
                if not room.started or message["phase"] != room.phase:
                    raise ActionError("该时段已经结束或还未开局。", code="STALE_PHASE")
                if not message["ready"] and room.remaining(player_id) == 0:
                    raise ActionError("本时段行动额度已用完。", code="BUDGET_EXCEEDED")
                if room.players[player_id]["personal"].get("combat"):
                    raise ActionError("请先结束战斗。", code="PLAYER_IN_COMBAT")
                room.players[player_id]["ready"] = message["ready"]
                room.revision += 1
                self._maybe_advance()
            elif operation == "start" and player_id == room.owner_id:
                room.start(self.connections.keys())
                room.revision += 1
            elif operation == "remove" and player_id == room.owner_id:
                self._remove_disconnected(message["seat"])
            else:
                raise ActionError("该房间操作不可用。", code="INVALID_REQUEST")
            self._broadcast()
            return {"ok": True, "lines": lines, "revision": room.revision, "phase": room.phase}
        except (ValueError, TypeError, KeyError) as error:
            return rejection(error)

    async def dispatch(self, player_id, outbox, message):
        if self.connections.get(player_id) is not outbox:
            return {"ok": False, "code": "STALE_CONNECTION", "reason": "该连接已失效。"}
        request_id = message.get("id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
            return {"ok": False, "code": "INVALID_REQUEST", "reason": "请求 ID 格式有误。"}
        key = (player_id, request_id)
        if key in self.requests:
            return self.requests[key]
        if key not in self.pending:
            async def run():
                try:
                    result = await self._request(player_id, outbox, message)
                    self.requests[key] = result
                    return result
                finally:
                    self.pending.pop(key, None)
            self.pending[key] = asyncio.create_task(run())
        return await asyncio.shield(self.pending[key])

    async def serve(self, receive, send):
        """Network and in-memory transports call the same connection handler."""
        outbox = asyncio.Queue(maxsize=64)
        player_id = None

        async def write():
            while True:
                message = await outbox.get()
                await asyncio.wait_for(send(message), timeout=10)
                if message["type"] == "closed":
                    return

        writer = asyncio.create_task(write())
        try:
            hello = await asyncio.wait_for(receive(), timeout=10)
            if hello is None:
                return
            player_id = self._join(hello, outbox)
            self._send(outbox, {"type": "joined", "player_id": player_id, "token": self.tokens[player_id]})
            self._maybe_advance()
            self._broadcast()
            while True:
                read = asyncio.create_task(receive())
                done, _ = await asyncio.wait((read, writer), return_when=asyncio.FIRST_COMPLETED)
                if writer in done:
                    read.cancel()
                    await asyncio.gather(read, return_exceptions=True)
                    return
                command = read.result()
                if command is None:
                    return
                response = await self.dispatch(player_id, outbox, command)
                self._send(outbox, {"type": "result", "id": command.get("id"), **response})
        except (ActionError, ValueError, ConnectionError, OSError) as error:
            if not writer.done():
                self._send(outbox, {"type": "closed", **rejection(error)})
                await asyncio.gather(writer, return_exceptions=True)
        finally:
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
            if player_id and self.connections.get(player_id) is outbox:
                del self.connections[player_id]
                self._broadcast()

    async def listen(self, host="127.0.0.1", port=0):
        async def accept(reader, writer):
            try:
                await self.serve(lambda: read_frame(reader), lambda message: write_frame(writer, message))
            finally:
                writer.close()
                await asyncio.gather(writer.wait_closed(), return_exceptions=True)
        return await asyncio.start_server(accept, host, port, limit=MAX_FRAME)


async def read_frame(reader):
    raw = await reader.readline()
    if not raw:
        return None
    message = json.loads(raw)
    if not isinstance(message, dict):
        raise ValueError("Each frame must be a JSON object.")
    return message


async def write_frame(writer, message):
    data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(data) >= MAX_FRAME:
        raise ValueError("Frame is too large.")
    writer.write(data)
    await writer.drain()


class Client:
    def __init__(self, send, receive, close):
        self.send, self.receive, self.close_connection = send, receive, close
        self.player_id = self.token = self.view = None
        self.pending = {}
        self.changed = asyncio.Condition()
        self.joined = asyncio.get_running_loop().create_future()
        self.reader = None
        self.disconnected = False

    async def join(self, *, name="", join_code=None, token=None):
        await self.send({"type": "hello", "protocol": PROTOCOL, "name": name,
                         "join_code": join_code, "token": token})
        self.reader = asyncio.create_task(self._read())
        await asyncio.wait_for(self.joined, timeout=10)
        await self.wait_view(lambda view: True)
        return self

    @classmethod
    async def connect(cls, host, port, **credentials):
        reader, writer = await asyncio.open_connection(host, port, limit=MAX_FRAME)

        async def close():
            writer.close()
            await writer.wait_closed()

        peer = cls(lambda message: write_frame(writer, message), lambda: read_frame(reader), close)
        try:
            return await peer.join(**credentials)
        except BaseException:
            await peer.close()
            raise

    async def _read(self):
        reason = "与房主的连接已断开。"
        try:
            while (message := await self.receive()) is not None:
                kind = message["type"]
                if kind == "joined":
                    self.player_id, self.token = message["player_id"], message["token"]
                    self.joined.set_result(None)
                elif kind == "view":
                    async with self.changed:
                        self.view = message["view"]
                        self.changed.notify_all()
                elif kind == "result":
                    future = self.pending.get(message["id"])
                    if future and not future.done():
                        future.set_result(message)
                elif kind == "closed":
                    reason = message.get("reason", reason)
                    break
        except (ValueError, OSError):
            pass
        finally:
            self.disconnected = True
            if not self.joined.done():
                self.joined.set_exception(ConnectionError(reason))
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(ConnectionError(reason))
            async with self.changed:
                self.changed.notify_all()

    async def request(self, operation, *, request_id=None, timeout=120, **fields):
        if self.reader is None or self.reader.done():
            raise ConnectionError("与房主的连接已断开。")
        key = request_id or uuid4().hex
        if key in self.pending:
            return await asyncio.wait_for(asyncio.shield(self.pending[key]), timeout)
        future = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            await self.send({**fields, "type": operation, "id": key})
            return await asyncio.wait_for(future, timeout)
        finally:
            self.pending.pop(key, None)

    async def wait_view(self, predicate, timeout=5):
        async with self.changed:
            await asyncio.wait_for(self.changed.wait_for(
                lambda: (self.view is not None and predicate(self.view)) or self.disconnected), timeout)
        if self.view is None or not predicate(self.view):
            raise ConnectionError("未收到房间视图。")
        return self.view

    async def close(self):
        await self.close_connection()
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
