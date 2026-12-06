"""Ren'Py adapter. The engine is the only owner of game state."""

from concurrent.futures import Future
from dataclasses import dataclass
import json
import os
from pathlib import Path
import threading
from time import monotonic

from talestate import Session
from talestate.narration import render_event
from talestate.savegame import list_saves, export_save, import_save
from talestate.memory import knowledge_text
from talestate.session import SleepTurn
from talestate.story import missed_plan_activity


class Settings:
    def __init__(self):
        self.base_url = os.environ.get("TALESTATE_API_BASE_URL", "https://api.deepseek.com/v1")
        self.api_key = os.environ.get("TALESTATE_API_KEY", "")
        self.model = os.environ.get("TALESTATE_MODEL", "deepseek-flash")


@dataclass
class SleepJob:
    local_rest: SleepTurn
    result: Future
    skip: threading.Event
    dawn_at: float
    deadline: float


class Client:
    def __init__(self, basedir):
        self.basedir = Path(basedir)
        self.worlds_dir = self.basedir / "game" / "worlds"
        self.data_dir = Path(os.environ.get("TALESTATE_DATA_DIR", self.basedir / "userdata"))
        self.settings = Settings()
        self.session = None
        self.worlds = sorted(self.worlds_dir.glob("*/world.json")) + sorted(
            (self.data_dir / "local-worlds").glob("*/world.json"))
        self.status = "选择一个世界，开始旅途。"
        self.busy = False
        self.sleep_job = None
        self.sleep_waiting = False
        self.pending = None
        self.thread = None
        self.media = {}
        self.selected_npc = None
        self.sound_sequence = 0
        self.input = ""
        self.archive_path = ""
        self.chat_inputs = {}
        self.map_destination = None
        self.map_plan = []
        self.map_transport_mode = "walk"
        self.error = ""
        self.clear_character_form()

    def clear_character_form(self):
        self.character_name = ""
        self.character_profession = ""
        self.custom_profession = ""
        self.character_stat_page = False
        self.character_stat_inputs = {}
        self.error = ""

    def continue_character(self):
        if not self.character_name.strip() or not self.character_profession:
            self.error = "请填写名字并选择专业。"
        elif any(row["id"] == self.character_profession and row.get("custom") for row in
                 self.view()["scenario"]["character_creation"]) and not self.custom_profession.strip():
            self.error = "请填写自定义专业。"
        else:
            self.error = ""
            self.character_stat_inputs = {row["id"]: self.character_stat_inputs.get(row["id"], "") for row in
                                          self.session.character_suggestions(self.character_profession)}
            self.character_stat_page = True

    def confirm_character(self):
        try:
            self.session.create_character(self.character_name, self.character_profession, self.custom_profession,
                                          stat_inputs=self.character_stat_inputs)
        except (ValueError, OSError) as error:
            self.error = str(error)
            return
        self.clear_character_form()

    def start(self, world_path=None, *, guided_opening=True):
        path = Path(world_path) if world_path else self.worlds[0]
        self.session = Session(path, self.data_dir, guided_opening=guided_opening)
        self.clear_character_form()
        self.apply_settings()
        self.refresh_media()
        self.status = "世界已载入。可以输入行动，或选择下方的行动按钮。"
        self.selected_npc = None
        self.map_destination = None
        self.map_plan = []
        self.map_transport_mode = "walk"
        self.sound_sequence = 0
        self.last_voice_event = None

    def refresh_media(self):
        media = self.session.world_dir / "media" / "manifest.json"
        self.media = json.loads(media.read_text(encoding="utf-8")) if media.exists() else {}

    def start_latest(self):
        folders = list_saves(self.data_dir)
        if folders:
            self.open_save(folders[0])
        else:
            self.start()
            legacy = self.data_dir / "saves" / self.session.world["world_id"] / "quick.json"
            if legacy.exists():
                self.session.restore(legacy)
                self.session.save()

    def saved_games(self):
        return [(str(path), json.loads((path / "save.json").read_text(encoding="utf-8")))
                for path in list_saves(self.data_dir)]

    def open_save(self, folder):
        if self.busy:
            return
        self.session = Session.open_save(folder, self.data_dir)
        self.clear_character_form()
        self.apply_settings()
        self.refresh_media()
        self.selected_npc = None
        self.map_destination = None
        self.map_plan = []
        self.map_transport_mode = "walk"
        self.sound_sequence = len(self.session.engine.state["events"])
        self.last_voice_event = None
        self.status = "已打开独立存档，世界、素材和人物记忆一起恢复。"

    def export_archive(self):
        if self.busy:
            return
        try:
            self.session.save()
            destination = self.data_dir / "exports" / (self.session.session_id + ".zip")
            destination.parent.mkdir(parents=True, exist_ok=True)
            export_save(self.session.session_dir, destination)
            self.archive_path = str(destination)
            self.status = "已导出：" + str(destination)
        except (ValueError, OSError) as error:
            self.status = str(error)

    def import_archive(self):
        if self.busy:
            return
        try:
            folder = import_save(self.archive_path.strip().strip('"'), self.data_dir)
            self.open_save(folder)
        except (ValueError, OSError) as error:
            self.status = str(error)

    def apply_settings(self):
        if self.session:
            self.session.configure(self.settings.base_url, self.settings.api_key, self.settings.model)
            self.status = ("模型配置已应用。" if self.session.provider.configured
                           else "可直接休息。配置模型后可体验人物对话和夜间见闻。")

    def view(self):
        return self.session.view() if self.session else None

    def map_points(self, view):
        size = view["map"]["size_km"]
        anchors = self.resource("maps", "region").get("points", {})
        points = []
        for row in view["map"]["locations"]:
            x, y = anchors.get(row["id"], (0.08 + 0.84 * row["position_km"][0] / size.get("width", 12),
                                          0.12 + 0.76 * row["position_km"][1] / size.get("height", 8)))
            points.append({**row, "x": x, "y": y})
        return points

    def map_paths(self, view, points, route_nodes):
        anchors = {row["id"]: (row["x"], row["y"]) for row in points}
        bends = self.resource("maps", "region").get("route_bends", {})
        preview = {frozenset((a, b)) for a, b in zip(route_nodes, route_nodes[1:])}
        paths = []
        for route in view["map"]["routes"]:
            a, b = route["from"], route["to"]
            paths.append(((anchors[a], *bends.get(f"{a}/{b}", ()), anchors[b]), frozenset((a, b)) in preview))
        return paths

    def map_preview(self, view, destination, mode="walk"):
        start = view["location"]["id"]
        layout, clock = view["map"], view["clock"]
        if (view["combat"] or view["scenario"]["ended"] or clock["night"] and clock["curfew"]
                or layout["modes"].get(mode, {}).get("vehicle") and layout["vehicle_location"] != start):
            return []
        planned = self.map_plan if mode == self.map_transport_mode else []
        engine = self.session.engine
        itineraries = engine.map.itineraries(
            start, destination, mode, layout["routes"], view["actions"],
            view["player"]["attributes"].get("coins", 0), planned,
        )
        return [{**row, "arrival_label": engine.arrival_label(row["minutes"])} for row in itineraries]

    def perform(self, action=None, npc=None):
        if self.busy:
            return
        if action in ("sleep", "wait_next_period", "wait_evening"):
            self._begin_sleep(action)
            return
        self._background(lambda: self.session.perform(action, npc_id=npc,
                         player_input="交谈" if npc else ""))

    @property
    def sleeping(self):
        return self.sleep_job is not None

    def _begin_sleep(self, action="sleep"):
        session = self.session
        try:
            rest = session.prepare_time_jump(action)
        except (ValueError, OSError) as error:
            self.status = self.error = str(error)
            return

        now = monotonic()
        job = SleepJob(rest, Future(), threading.Event(), now + 1.6, now + 12)
        self.sleep_job = job
        self.sleep_waiting = False
        self.busy = True
        self.status = self.error = ""

        def work():
            try:
                job.result.set_result(session.enrich_sleep(rest, job.skip.is_set))
            except Exception as error:
                job.result.set_exception(error)

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def fast_forward_sleep(self):
        if self.sleep_job is not None:
            self._finish_sleep(self.sleep_job)

    def _finish_sleep(self, job):
        self.sleep_job = None
        try:
            if job.result.done():
                rest = job.result.result()
            else:
                job.skip.set()
                rest = job.local_rest
            self.session.finish_sleep(rest)
        except Exception as error:
            self.status = self.error = str(error)
        finally:
            self.busy = False

    def submit(self):
        if self.busy or not self.input.strip():
            return
        text = self.input
        def send():
            result = self.session.take_turn(text)
            if self.input == text:
                self.input = ""
            return result
        self._background(send)

    def chat(self, npc_id):
        if self.busy:
            return
        text = self.chat_inputs.get(npc_id, "").strip()
        if not text:
            return
        def send():
            result = self.session.take_turn(text, npc_id=npc_id)
            if self.chat_inputs.get(npc_id, "").strip() == text:
                self.chat_inputs[npc_id] = ""
            return result
        self._background(send)

    def open_chat(self, npc_id):
        self.selected_npc = npc_id
        self.chat_inputs.setdefault(npc_id, "")
        self.error = ""
        if self.busy or not self.session.provider.configured or npc_id not in self.session.engine.present_npcs():
            return
        if not self.session.has_task_opening(npc_id):
            return
        self._background(lambda: self.session.greet(npc_id))

    def character_definition(self, npc_id):
        record = self.memory(npc_id)
        return {"profile": record["profile"], **record.get("settings", {})}

    def known_text(self, row):
        return knowledge_text(row)

    def chat_history(self, npc_id):
        lines = []
        for row in self.session.dialogues.get(npc_id, []):
            if row["player"]:
                lines.append({"id": row["event_id"] + ".player", "speaker": "你", "text": str(row["player"])})
            lines.append({"id": row["event_id"], "speaker": self.session.engine.name(npc_id), "text": str(row["npc"])})
        return lines

    def shop_stock(self, npc_id):
        from talestate.exchange import shop_stock
        return shop_stock(self.session.engine, npc_id)

    def buy(self, npc_id, item_id):
        if not self.busy:
            self._background(lambda: self.session.buy(npc_id, item_id))

    def equip(self, item_id, remove=False):
        if not self.busy:
            self._background(lambda: self.session.equip(item_id, remove))

    def lessons(self, npc_id):
        from talestate.magic import lessons
        return lessons(self.session.engine, npc_id)

    def element_name(self, element):
        from talestate.magic import ELEMENTS
        return ELEMENTS.get(element, "无")

    def learn(self, npc_id, spell_id):
        if not self.busy:
            self._background(lambda: self.session.learn(npc_id, spell_id))

    def use_item(self, item_id):
        if not self.busy:
            self._background(lambda: self.session.use_item(item_id))

    def portrait_expression(self, npc_id):
        return self.memory(npc_id).get("expression", "neutral")

    def npc_activity(self, npc_id):
        slot = self.session.engine.npc_slot(npc_id)
        return (missed_plan_activity(self.session.engine, npc_id)
                or (slot or {}).get("activity")
                or self.memory(npc_id).get("daily_state", {}).get("activity", ""))

    def _background(self, operation):
        self.busy = True
        self.status = "…"
        self.error = ""

        def work():
            try:
                lines = operation()
                self.pending = (True, lines)
            except Exception as error:
                rejection = getattr(error, "rejection", None)
                if rejection:
                    from talestate.narration import rejection_feedback
                    self.pending = (False, rejection_feedback(rejection))
                else:
                    self.pending = (False, str(error))

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def poll(self):
        if self.sleep_job is not None:
            job = self.sleep_job
            now = monotonic()
            if now >= job.deadline or (job.result.done() and now >= job.dawn_at):
                self._finish_sleep(job)
            return
        if self.pending is None:
            return
        ok, result = self.pending
        self.pending = None
        self.busy = False
        self.status = "" if ok else result
        self.error = "" if ok else result
        if ok:
            for line in result:
                if line.get("npc_id"):
                    self.selected_npc = line["npc_id"]

    def save(self):
        if self.busy:
            return
        try:
            self.session.save()
            self.status = "进度已保存，NPC 记忆也已一起保存。"
        except OSError:
            self.status = "保存失败，请确认游戏目录可以写入。"

    def resolve_risk(self, confirmed):
        if not self.busy:
            self._background(lambda: self.session.resolve_risk(confirmed))

    def load_before_risk(self):
        if self.busy:
            return
        try:
            self.session.load("before_risk")
            self.map_destination = None
            self.map_plan = []
            self.sound_sequence = len(self.session.engine.state["events"])
            self.error = ""
            self.status = "已回到进入危险区域前。"
        except (OSError, ValueError) as error:
            self.error = self.status = str(error)

    def load(self):
        if self.busy:
            return
        try:
            # The current fresh playthrough is excluded when continuing another save.
            current = self.session.session_dir / "snapshots" / "quick.json"
            folders = list_saves(self.data_dir, self.session.world["world_id"])
            if current.exists():
                self.session.load()
            elif folders and folders[0] != self.session.session_dir:
                self.open_save(folders[0])
            else:
                self.session.load()
            self.status = "进度与 NPC 记忆已恢复。"
        except FileNotFoundError:
            self.status = "这个世界还没有快速存档。"
        except ValueError as error:
            self.status = str(error)

    def resource(self, kind, key):
        value = self.media.get(kind, {}).get(key, {})
        return value if isinstance(value, dict) else {"file": value}

    def memory_event_text(self, event):
        return render_event(self.session.engine, event)

    def resource_file(self, kind, key):
        value = self.resource(kind, key).get("file")
        if not isinstance(value, str) or not value or not self.session:
            return None
        root = self.session.world_dir.resolve()
        path = (root / value).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            return None
        return path.as_posix()

    def scene_background(self, location):
        key = location.get("background", location["id"])
        return self.resource_file("backgrounds", key) or self.resource_file("backgrounds", "default")

    def memory(self, npc_id):
        if not npc_id or npc_id not in self.session.memory.records:
            return None
        return self.session.memory.records[npc_id]
