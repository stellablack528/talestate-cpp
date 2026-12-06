"""Small tkinter authoring window. Start with python -m tools.world_builder.ui."""
from __future__ import annotations

import json
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
from tempfile import TemporaryDirectory
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .builder import (
    BuilderError, DRAFT_FORMAT, FORMAT, DEFAULT_MODEL, MEDIEVAL_NAME_REFERENCE, ROOT, SOURCE_SIZE_ADVISORY,
    _runtime_content, compile, export, export_cartridge, generate, import_world, preview, read_json, source_size_warning, write_json,
)


class WorldBuilderWindow(ttk.Frame):
    def __init__(self, master: tk.Tk):
        super().__init__(master, padding=12)
        self.pack(fill="both", expand=True)
        master.title("世界创作器")
        master.geometry("1050x780")
        master.minsize(760, 560)
        self.results: Queue = Queue()
        self.busy = False
        self.draft_world_dir: Path | None = None
        self.cartridge = None
        self.buttons: list[ttk.Button] = []
        self.base_url = tk.StringVar(value=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
        self.api_key = tk.StringVar(value=os.environ.get("OPENAI_API_KEY", ""))
        self.model = tk.StringVar(value=os.environ.get("OPENAI_MODEL") or DEFAULT_MODEL)
        self.world_id = tk.StringVar(value="my-world")
        self.status = tk.StringVar(value="导入设定后生成，或预览无需 Key 的示例。Key 仅保留在内存中。")
        self.source_warning = tk.StringVar(value="")

        settings = ttk.LabelFrame(self, text="生成设置", padding=8)
        settings.pack(fill="x")
        settings.columnconfigure(1, weight=1)
        settings.columnconfigure(3, weight=1)
        for label, variable, row, column, secret in (
            ("API 地址（含 /v1）", self.base_url, 0, 0, False),
            ("模型", self.model, 0, 2, False),
            ("API Key", self.api_key, 1, 0, True),
            ("世界 ID", self.world_id, 1, 2, False),
        ):
            ttk.Label(settings, text=label).grid(row=row, column=column, sticky="w", padx=(0, 8), pady=4)
            ttk.Entry(settings, textvariable=variable, show="*" if secret else "").grid(
                row=row, column=column + 1, sticky="ew", padx=(0, 12), pady=4)

        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x", pady=8)
        for text, command in (
            ("导入 UTF-8 设定", self.import_sources),
            ("预览示例", self.load_example),
            ("调用模型生成", self.generate_draft),
            ("打开草案或世界包", self.open_draft),
            ("保存草案", self.save_draft),
        ):
            self._button(toolbar, text, command)

        ttk.Label(self, textvariable=self.source_warning, foreground="#8b4b16",
                  wraplength=720).pack(fill="x", pady=(0, 6))
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True)
        source_tab, draft_tab = ttk.Frame(self.tabs), ttk.Frame(self.tabs)
        self.tabs.add(source_tab, text="世界设定原文")
        self.tabs.add(draft_tab, text="可编辑 draft JSON")
        self.source = ScrolledText(source_tab, wrap="word", undo=True, font=("Microsoft YaHei UI", 11))
        self.source.pack(fill="both", expand=True)
        self.draft = ScrolledText(draft_tab, wrap="none", undo=True, font=("Consolas", 11))
        self.draft.pack(fill="both", expand=True)
        names_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(names_tab, text="NPC 命名与参考")
        ttk.Label(names_tab, text='命名规则（可留空，按世界观识别）。可用 profile 选择 western_medieval 或 western_modern。',
                  wraplength=760).pack(anchor="w")
        self.naming = ScrolledText(names_tab, wrap="word", undo=True, height=5)
        self.naming.pack(fill="x")
        ttk.Label(names_tab, text="文学参考（可选）。可粘贴作者摘记、命名习惯和出处，会随生成请求发送。").pack(anchor="w", pady=(10, 4))
        self.naming_references = ScrolledText(names_tab, wrap="word", undo=True, height=8)
        self.naming_references.pack(fill="both", expand=True)
        for editor in (self.source, self.naming_references):
            editor.bind("<<Modified>>", self._refresh_source_warning)
        self._refresh_source_warning()
        self._button(names_tab, "加入中世纪参考示例", self.add_naming_reference)
        bottom = ttk.Frame(self)
        bottom.pack(fill="x", pady=(8, 0))
        self._button(bottom, "检查草案", self.check_draft)
        self._button(bottom, "多人设置", self.edit_multiplayer)
        self._button(bottom, "试玩调试", self.play_preview)
        self._button(bottom, "导出 ZIP 世界包", self.export_zip)
        self._button(bottom, "编译并导出到 worlds/<id>", self.export_draft)
        ttk.Label(self, textvariable=self.status, wraplength=980).pack(fill="x", pady=(8, 0))
        self.after(100, self._poll)

    def _button(self, parent, label, command):
        button = ttk.Button(parent, text=label, command=lambda: self._guard(command))
        button.pack(side="left", padx=(0, 6))
        self.buttons.append(button)
        return button

    def _guard(self, operation):
        try:
            operation()
        except Exception as exc:
            self._error(exc)

    def _refresh_source_warning(self, event=None):
        if event is not None:
            if not event.widget.edit_modified():
                return
            event.widget.edit_modified(False)
        characters = sum(len(editor.get("1.0", "end-1c").strip())
                         for editor in (self.source, self.naming_references))
        self.source_warning.set(source_size_warning(characters)
                                or f"建议单次提交的设定和命名参考合计控制在 {SOURCE_SIZE_ADVISORY:,} 个字符以内。")

    def _error(self, exc):
        self.status.set("失败：" + str(exc))
        messagebox.showerror("世界创作器", str(exc), parent=self.winfo_toplevel())

    def _read_draft(self):
        value = json.loads(self.draft.get("1.0", "end-1c"))
        if not isinstance(value, dict):
            raise ValueError("草案 JSON 需要是一个对象。")
        return value

    def _show_draft(self, value, *, world_dir=None, cartridge=None):
        if self.cartridge:
            self.cartridge.cleanup()
        self.cartridge = cartridge
        self.draft_world_dir = world_dir
        self.draft.delete("1.0", "end")
        self.draft.insert("1.0", json.dumps(value, ensure_ascii=False, indent=2))
        self.world_id.set(value.get("definition", {}).get("world_id", self.world_id.get()))
        self.tabs.select(1)

    def _may_replace_draft(self):
        return not self.draft.get("1.0", "end-1c").strip() or messagebox.askyesno(
            "替换草案", "此操作会替换窗口中的草案。未保存的编辑会丢失，继续吗？", parent=self.winfo_toplevel())

    def import_sources(self):
        paths = filedialog.askopenfilenames(parent=self.winfo_toplevel(), title="导入 UTF-8 设定",
                                             filetypes=[("文本与 Markdown", "*.txt *.md"), ("所有文件", "*.*")])
        if not paths:
            return
        # Read before changing the editor so a decoding failure keeps its content.
        text = "\n\n".join(f"【{Path(p).name}】\n{Path(p).read_text(encoding='utf-8-sig')}" for p in paths)
        if self.source.get("1.0", "end-1c").strip():
            self.source.insert("end", "\n\n")
        self.source.insert("end", text)
        self.tabs.select(0)
        self.status.set(f"已导入 {len(paths)} 份设定，可继续编辑原文。")

    def add_naming_reference(self):
        current = self.naming_references.get("1.0", "end-1c").strip()
        if MEDIEVAL_NAME_REFERENCE not in current:
            self.naming_references.insert("end", ("\n\n" if current else "") + MEDIEVAL_NAME_REFERENCE)

    def load_example(self):
        if not self._may_replace_draft():
            return
        value = preview()
        # Never point a preview at the shared lighthouse world by default.
        value["definition"]["world_id"] = "lighthouse-preview"
        self._show_draft(value)
        self.status.set("已载入离线示例，默认导出到 worlds/lighthouse-preview；不会覆盖共享灯塔。")

    def open_draft(self):
        path = filedialog.askopenfilename(parent=self.winfo_toplevel(), title="打开草案或世界包",
                                          filetypes=[("草案和世界包", "*.json *.zip")])
        if not path or not self._may_replace_draft():
            return
        cartridge = None
        world_dir = None
        if Path(path).suffix.lower() == ".zip":
            cartridge = self._temporary_world()
            world_dir = Path(cartridge.name) / "world"
            try:
                value = import_world(path, directory=world_dir)
            except Exception:
                cartridge.cleanup()
                raise
        else:
            value = read_json(path)
            if isinstance(value, dict) and value.get("format") == FORMAT:
                value = import_world(path)
                world_dir = Path(path).parent
        if not isinstance(value, dict) or value.get("format") != DRAFT_FORMAT:
            raise ValueError("请选择可编辑草案或世界包里的 world.json。")
        self._show_draft(value, world_dir=world_dir, cartridge=cartridge)
        self.source.delete("1.0", "end")
        self.source.insert("1.0", "\n\n".join(s["text"] for s in value.get("sources", [])))
        self.naming.delete("1.0", "end")
        if "npc_naming" in value["definition"]:
            self.naming.insert("1.0", json.dumps(value["definition"]["npc_naming"], ensure_ascii=False, indent=2))
        self.naming_references.delete("1.0", "end")
        self.naming_references.insert("1.0", value.get("naming_references", ""))
        self.status.set("已打开：" + path)

    def save_draft(self):
        value = self._read_draft()
        path = filedialog.asksaveasfilename(parent=self.winfo_toplevel(), title="保存可编辑草案",
                                          defaultextension=".json", initialfile="world-draft.json",
                                          filetypes=[("JSON", "*.json")])
        if path:
            write_json(path, value)
            self.status.set("已保存草案：" + path)

    def _set_busy(self, value):
        self.busy = value
        for button in self.buttons:
            button.configure(state="disabled" if value else "normal")
        self.draft.configure(state="disabled" if value else "normal")

    def generate_draft(self):
        source = self.source.get("1.0", "end-1c").strip()
        if not source:
            raise ValueError("请先导入或填写世界设定。")
        if not self.model.get().strip():
            raise ValueError("请填写模型名称。")
        if not self._may_replace_draft():
            return
        # Capture all Tk values on the main thread; the worker only calls the API.
        policy = self.naming.get("1.0", "end-1c").strip()
        kwargs = dict(base_url=self.base_url.get().strip(), model=self.model.get().strip(),
                      api_key=self.api_key.get(), world_id=self.world_id.get().strip() or None,
                      npc_naming=json.loads(policy) if policy else None,
                      naming_references=self.naming_references.get("1.0", "end-1c").strip())
        self._set_busy(True)
        self.status.set("正在生成并校验草案。发现可定位的问题时，最多请求两次局部修复。")

        def worker():
            try:
                value = generate([{"id": "editor", "name": "创作窗口设定", "text": source}], **kwargs)
                self.results.put((True, value))
            except Exception as exc:
                self.results.put((False, exc))

        Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            succeeded, value = self.results.get_nowait()
        except Empty:
            pass
        else:
            self._set_busy(False)
            if succeeded:
                self._show_draft(value)
                usage = value.get("generation", {}).get("usage", {})
                self.status.set("草案已通过整包校验，可以编辑或导出。用量：" + json.dumps(usage, ensure_ascii=False))
            elif isinstance(value, BuilderError) and value.draft is not None:
                self._show_draft(value.draft)
                self.status.set("自动修复未通过。原始草案已打开，可以修改后重新检查。")
                messagebox.showerror("草案仍有校验错误", str(value), parent=self.winfo_toplevel())
            else:
                self._error(value)
        self.after(100, self._poll)

    def check_draft(self):
        bundle = compile(self._read_draft(), world_dir=self.draft_world_dir)
        self.status.set(f"检查通过：{len(bundle['definition']['locations'])} 个地点，"
                        f"{len(bundle['npc_seeds'])} 个 NPC，{len(bundle['definition']['quests'])} 项任务。")
        self._show_warnings(bundle["diagnostics"])

    def _show_warnings(self, diagnostics):
        warnings = [f"{row['path']}  {row['message']}" for row in diagnostics if row["severity"] == "WARNING"]
        if warnings:
            messagebox.showwarning("世界包检查提醒", "\n\n".join(warnings), parent=self.winfo_toplevel())

    def edit_multiplayer(self):
        draft = self._read_draft()
        definition = draft["definition"]
        _runtime_content()
        from talestate.room_config import ROOM_DEFAULTS, multiplayer_issues

        previous = definition.get("multiplayer")
        config = {**ROOM_DEFAULTS, **(previous if isinstance(previous, dict) else {})}
        window = tk.Toplevel(self)
        window.title("世界包多人设置")
        window.transient(self.winfo_toplevel())
        window.grab_set()
        panel = ttk.Frame(window, padding=16)
        panel.pack(fill="both", expand=True)
        enabled = tk.BooleanVar(window, value=config["enabled"] is True)
        ttk.Checkbutton(panel, text="允许联机", variable=enabled).grid(row=0, columnspan=2, sticky="w")
        fields = {}
        for row, (key, label, options) in enumerate((
            ("min_players", "最少人数", (1, 2, 3, 4)),
            ("max_players", "最多人数", (1, 2, 3, 4)),
            ("roam_mode", "探索方式", ("party_together", "free_roam")),
            ("time_sync", "时间同步", ("vote_advance", "action_budget")),
        ), 1):
            ttk.Label(panel, text=label).grid(row=row, column=0, padx=(0, 8), pady=3, sticky="w")
            field = ttk.Combobox(panel, values=options, state="readonly", width=20)
            field.set(config[key] if config[key] in options else ROOM_DEFAULTS[key])
            field.grid(row=row, column=1, pady=3)
            fields[key] = field

        def save_settings():
            definition["multiplayer"] = {**config, "enabled": enabled.get(),
                                          **{key: int(field.get()) if key.endswith("_players") else field.get()
                                             for key, field in fields.items()}}
            if issues := multiplayer_issues(definition):
                messagebox.showerror("多人配置有误", issues[0]["message"], parent=window)
                return
            self.draft.delete("1.0", "end")
            self.draft.insert("1.0", json.dumps(draft, ensure_ascii=False, indent=2))
            self.status.set("多人配置已写入当前草案。")
            window.destroy()

        ttk.Button(panel, text="写入草案", command=save_settings).grid(row=5, column=1, sticky="e", pady=(8, 0))

    def _temporary_world(self):
        workspace = ROOT / "tools" / "world_builder" / "work"
        workspace.mkdir(parents=True, exist_ok=True)
        return TemporaryDirectory(dir=workspace)

    def _stage_draft(self, directory):
        bundle = compile(self._read_draft(), world_dir=self.draft_world_dir)
        media = self.draft_world_dir / "media" if self.draft_world_dir else None
        if media and media.is_dir():
            shutil.copytree(media, directory / "media")
        return export(bundle, directory)

    def export_zip(self):
        filename = filedialog.asksaveasfilename(parent=self.winfo_toplevel(), title="导出 ZIP 世界包",
                                                defaultextension=".zip", filetypes=[("ZIP 世界包", "*.zip")])
        if filename:
            with self._temporary_world() as temporary:
                directory = Path(temporary) / "world"
                self._stage_draft(directory)
                result = export_cartridge(directory, filename)
            self.status.set("已导出 " + result["zip"])
            self._show_warnings(result["diagnostics"])

    def play_preview(self):
        temporary = self._temporary_world()
        try:
            folder = Path(temporary.name)
            self._stage_draft(folder / "world")
            from talestate.session import Session
            session = Session(folder / "world", folder / "play", guided_opening=True)
        except Exception:
            temporary.cleanup()
            raise
        world_preview(self, session, temporary)

    def export_draft(self):
        bundle = compile(self._read_draft())
        # Export uses the ID in the edited JSON, never an unrelated settings value.
        world_id = bundle["definition"]["world_id"]
        private_world = ROOT / "userdata" / "local-worlds" / world_id
        target = private_world if (private_world / "world.json").is_file() else ROOT / "worlds" / world_id
        if target.exists() and not messagebox.askyesno(
            "确认覆盖已有世界",
            f"目标：{target}\n\n将覆盖 world.json 和本次导出的 NPC 初始文件。\n"
            "media 目录及其他已有文件会保留；world.json 中的媒体引用以当前草案为准。\n\n确定导出吗？",
            parent=self.winfo_toplevel()
        ):
            self.status.set("已取消导出，已有世界未修改。")
            return
        result = export(bundle, target)
        self.status.set("导出成功：" + result["world"])
        self._show_warnings(result["diagnostics"])


def world_preview(parent, session, temporary):
    window = tk.Toplevel(parent)
    window.title("世界包试玩调试")
    window.geometry("880x680")
    panel = ttk.Frame(window, padding=12)
    panel.pack(fill="both", expand=True)
    controls = ttk.Frame(panel)
    controls.pack(fill="x")
    output = ScrolledText(panel, state="disabled", wrap="word")
    output.pack(fill="both", expand=True, pady=8)
    command = ttk.Entry(panel)
    command.pack(fill="x")
    npc = ttk.Combobox(controls, state="readonly", width=18)

    def refresh(lines=(), error=""):
        view = session.view()
        npc["values"] = ("", *view["present_npcs"])
        if npc.get() not in npc["values"]:
            npc.set("")
        track = {"action_rejection": view["action_rejection"], "state_diff": view["state_diff"]}
        action_list = "\n".join(
            f"{row['id']}  {row['name']} · {row['estimated_minutes']} 分钟 · {row['arrival_label']}"
            + (f" · {row['locked_reason']}" if row["locked_reason"] else "") for row in view["actions"])
        reply = "\n".join(f"{row['speaker']}  {row['text']}" for row in lines if row["text"])
        prologue = view["scenario"]["prologue"]
        scene = f"{view['location']['name']} · 第 {view['clock']['day']} 天 {view['clock']['label']}"
        opening = prologue["title"] + "\n" + prologue["text"] if prologue else ""
        rendered = "\n\n".join(part for part in (scene, opening, error, reply,
            json.dumps(track, ensure_ascii=False, indent=2), "可执行的行动\n" + action_list) if part)
        output.configure(state="normal")
        output.delete("1.0", "end")
        output.insert("end", rendered)
        output.configure(state="disabled")

    def run():
        text = command.get().strip()
        if not text:
            return
        try:
            lines = session.take_turn(text, npc_id=npc.get() or None)
        except ValueError as error:
            refresh(error=str(error))
        else:
            refresh(lines)
            command.delete(0, "end")

    if session.engine.character_pending():
        professions = session.world["scenario"]["character_creation"]["professions"]
        name = ttk.Entry(controls, width=18)
        name.insert(0, session.engine.name(session.engine.player))
        name.pack(side="left")
        profession = ttk.Combobox(controls, values=[row["label"] for row in professions], state="readonly", width=16)
        profession.current(0)
        profession.pack(side="left", padx=4)
        custom = ttk.Entry(controls, width=18)
        custom.pack(side="left")

        def create():
            try:
                lines = session.create_character(name.get(), professions[profession.current()]["id"], custom.get())
            except ValueError as error:
                refresh(error=str(error))
            else:
                for widget in (name, profession, custom, confirmation):
                    widget.destroy()
                refresh(lines)

        confirmation = ttk.Button(controls, text="创建角色", command=create)
        confirmation.pack(side="left", padx=4)
    ttk.Label(controls, text="交谈对象").pack(side="left")
    npc.pack(side="left", padx=4)
    ttk.Button(panel, text="执行", command=run).pack(anchor="e", pady=(6, 0))
    command.bind("<Return>", lambda _: run())
    window.bind("<Destroy>", lambda event: temporary.cleanup() if event.widget is window else None)
    refresh()


def main():
    root = tk.Tk()
    WorldBuilderWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
