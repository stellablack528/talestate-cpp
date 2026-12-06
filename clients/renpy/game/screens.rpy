screen tale_scene(view):
    $ scene_key = view["location"].get("background", view["location"]["id"])
    $ art = tale.resource("backgrounds", scene_key)
    $ art_file = tale.scene_background(view["location"])
    if art_file:
        add art_file xysize (config.screen_width, config.screen_height) fit "cover"
    elif scene_key == "forest":
        add Solid("#25382c")
        add Solid("#3c4c32") ypos 370 ysize 530
        for x in range(50, 1450, 170):
            add Solid("#253023") xpos x ypos 70 xsize 140 ysize 440
            add Solid("#443e2d") xpos (x + 55) ypos 320 xsize 28 ysize 240
    else:
        # Code-native placeholders: real image files can replace these in the manifest.
        add Solid(art.get("sky", "#14333f"))
        add Solid(art.get("sea", "#244a55")) ypos 360 ysize 540
        add Solid("#9da89322") ypos 325 ysize 4
        for y in range(430, 900, 90):
            add Solid("#d0ded40b") xpos 440 ypos y xsize 1000 ysize 2
        if art.get("layout") == "lighthouse":
            add Solid("#e8dfb9") xpos 980 ypos 160 xsize 86 ysize 280
            add Solid("#b9a772") xpos 970 ypos 145 xsize 106 ysize 30
            add Solid("#eaca7e") xpos 990 ypos 170 xsize 66 ysize 40
            add Solid("#f5e5ac15") xpos 730 ypos 170 xsize 600 ysize 70
        elif art.get("layout") == "home":
            add Solid("#4c3d35") xpos 790 ypos 250 xsize 430 ysize 350
            add Solid("#bda87b") xpos 750 ypos 240 xsize 510 ysize 25
            add Solid("#d8b66a") xpos 840 ypos 320 xsize 110 ysize 110
            add Solid("#292a2b") xpos 1040 ypos 380 xsize 100 ysize 220
        elif art.get("layout") == "harbor":
            add Solid("#2a2629") xpos 490 ypos 320 xsize 160 ysize 180
            add Solid("#3c3635") xpos 660 ypos 360 xsize 190 ysize 140
            add Solid("#8a7b61") xpos 440 ypos 490 xsize 880 ysize 13
            for x in range(480, 1360, 130):
                add Solid("#514b43") xpos x ypos 495 xsize 12 ysize 110
    add Solid("#07171da8" if view["clock"]["night"] else "#07171d55")

screen tale_opening_background(v):
    if tale.scene_background(v["location"]):
        use tale_scene(v)
        add Solid("#07171d66")
    else:
        add Solid("#102a32")

screen tale_game():
    tag game
    $ v = tale.view()
    default history_scroll = ui.adjustment(ranged=tale_history_ranged)
    if v["scenario"]["character_creation"]:
        if tale.character_stat_page:
            use tale_character_stats_form(v)
        else:
            use tale_character_creation(v)
    elif v["scenario"]["prologue"] and v["scenario"]["started"]:
        use tale_prologue(v)
    else:
        use tale_play(v, history_scroll)

screen tale_prologue(v):
    $ scene = v["scenario"]["prologue"]
    $ narrator = scene.get("narration_only", False)
    default prologue_input = FieldInputValue(tale, "input", default=False)
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action Show("tale_settings")
    use tale_opening_background(v)
    textbutton "设置" xpos 1290 ypos 27 action Show("tale_settings")
    frame:
        xalign 0.5 yalign 0.53 xsize 1052 ysize 725 padding (46,32)
        background Solid("#182522")
        vbox:
            spacing 18 xfill True
            text v["title"] size 21 color "#c9ae78" substitute False
            if v["player"]["profession"]:
                text (v["player"]["name"] + "  /  " + v["player"]["profession"]) size 19 color "#bfb69e" substitute False
            text scene["title"] size 36 color "#eee5d1" substitute False
            viewport:
                ysize (388 if narrator else 320) xfill True mousewheel True draggable True scrollbars "vertical"
                vbox:
                    spacing 16
                    if v["history"] and not narrator:
                        text v["history"][-1]["text"] size 22 color "#d9cbb0" xmaximum 910 substitute False
                    text scene["text"] size 24 color "#eee5d1" xmaximum 910 substitute False
            if narrator:
                textbutton "进入故事" xalign 1.0 text_size 22 action Function(tale_action, "prologue.continue") sensitive not tale.busy
            else:
                text "你想说什么，或者做什么？" size 21 color "#d9cbb0"
                hbox:
                    spacing 12
                    button:
                        xsize 820 ysize 56 padding (15,8) background Solid("#263832")
                        action prologue_input.Enable()
                        input value prologue_input length 2000 xmaximum 770 copypaste True action Function(tale.submit)
                    textbutton "发送" action Function(tale.submit) sensitive not tale.busy
            if tale.error:
                text tale.error size 17 color "#e4b38b" substitute False

screen tale_character_creation(v):
    default character_name_input = FieldInputValue(tale, "character_name", default=False)
    default custom_profession_input = FieldInputValue(tale, "custom_profession", default=False)
    $ choices = v["scenario"]["character_creation"]
    key "game_menu" action Show("tale_settings")
    use tale_opening_background(v)
    textbutton "设置" xpos 1290 ypos 27 action Show("tale_settings")
    frame:
        xalign 0.5 yalign 0.5 xsize 1052 ysize 756 padding (42,32)
        background Solid("#182522")
        vbox:
            xfill True spacing 13
            text v["title"] size 22 color "#d0b37c" substitute False
            text "创建角色" size 42 color "#eee5d1"
            text "名字" size 22 color "#ddd3bb"
            button:
                xfill True ysize 57 padding (14,12) background Solid("#263832")
                action character_name_input.Enable()
                input value character_name_input copypaste True length 24 xmaximum 922 size 24
            text "专业" size 22 color "#ddd3bb"
            vbox:
                spacing 8
                for row_start in range(0, len(choices), 3):
                    hbox:
                        spacing 10
                        for option in choices[row_start:row_start + 3]:
                            button:
                                xsize 312 ysize 82 padding (16,9)
                                background Solid("#475945" if tale.character_profession == option["id"] else "#263832")
                                hover_background Solid("#53664e")
                                action [SetField(tale, "character_profession", option["id"]), SetField(tale, "error", "")]
                                vbox:
                                    spacing 4
                                    text option["label"] color "#eee5d1" size 22 substitute False
                                    if option.get("unit"):
                                        text option["unit"] color "#cfcaac" size 16 substitute False
            if any(option.get("custom") and option["id"] == tale.character_profession for option in choices):
                text "自定义专业" size 19 color "#ddd3bb"
                button:
                    xfill True ysize 56 padding (14,12) background Solid("#263832")
                    action custom_profession_input.Enable()
                    input value custom_profession_input copypaste True length 24 xmaximum 922 size 23
            if tale.error:
                text tale.error xmaximum 915 size 19 color "#e4b38b" substitute False
        if tale.session.character_suggestions(tale.character_profession):
            textbutton "下一步：角色属性" xalign 1.0 yalign 1.0 text_size 23 padding (24,14):
                action Function(tale.continue_character)
        else:
            textbutton "确认并进入故事" xalign 1.0 yalign 1.0 text_size 23 padding (24,14):
                action [Function(tale.confirm_character), Function(tale_sync_audio)]

screen tale_character_stats_form(v):
    $ fields = tale.session.character_suggestions(tale.character_profession)
    use tale_opening_background(v)
    frame:
        xalign 0.5 yalign 0.5 xsize 930 ysize 715 padding (42,34)
        background Solid("#182522")
        vbox:
            xfill True spacing 18
            text v["title"] size 22 color "#d0b37c" substitute False
            text "角色属性" size 40 color "#eee5d1"
            text "按你的角色填写。留空会采用建议值。" size 20 color "#d2c6a9"
            viewport:
                ysize 375 xfill True mousewheel True draggable True scrollbars "vertical"
                vbox:
                    xfill True spacing 12
                    for field in fields:
                        $ field_input = DictInputValue(tale.character_stat_inputs, field["id"], default=False)
                        hbox:
                            spacing 16
                            text field["label"] xsize 185 size 23 yalign 0.5 substitute False
                            button:
                                xsize 120 ysize 50 padding (10,8) background Solid("#263832")
                                action field_input.Enable()
                                input value field_input copypaste True allow "0123456789０１２３４５６７８９" length 5 size 23
                            text ("建议 " + str(field["suggested"]) + "，范围 " + str(field["min"]) + "–" + str(field["max"])) size 19 yalign 0.5 color "#d2c6a9"
                        if field.get("description"):
                            text field["description"] size 17 color "#c1c5ae" xmaximum 805 substitute False
            if tale.error:
                text tale.error size 20 color "#e4b38b" substitute False
        hbox:
            xalign 1.0 yalign 1.0 spacing 12
            textbutton "返回" action [SetField(tale, "character_stat_page", False), SetField(tale, "error", "")]
            textbutton "确认并进入故事" action [Function(tale.confirm_character), Function(tale_sync_audio)]

screen tale_play(v, history_scroll):
    $ world_lines = [line for line in v["history"] if line["kind"] in ("fact", "narration")]
    default world_input = FieldInputValue(tale, "input", default=False)
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action Show("tale_settings")
    add Solid("#171b18")
    use tale_scene(v)

    frame:
        xpos 28 ypos 24 xsize 1384 ysize 80
        background Solid("#171b19ed") padding (24,15)
        add Solid("#ac8e5355") ypos 61 ysize 1
        hbox:
            spacing 24 yalign 0.5
            text "TALESTATE" color "#c9ae78" size 27 kerning 2
            text v["title"] size 21 color "#ddd3bb" substitute False
        vbox:
            xpos 752 yalign 0.5 spacing 8
            text ("第 " + str(v["clock"]["day"]) + " 天   " + v["clock"]["label"] + ("  夜" if v["clock"]["night"] else "  昼")) size 19 color "#d6c49a"
            bar value StaticValue(v["clock"]["day_fraction"], 1.0) xsize 365 ysize 5 thumb None
        textbutton "设置" xalign 1.0 yalign 0.5 action Show("tale_settings")

    frame:
        xpos 28 ypos 124 xsize 312 ysize 748
        background Solid("#1b211eeb") padding (24,24)
        vbox:
            spacing 18
            text ("旅人手记" if v["scenario"]["show_stats"] else "调查员") style "section_title"
            text v["player"]["name"] size 33 substitute False
            if v["player"]["profession"]:
                text v["player"]["profession"] size 20 color "#d2c6a9" xmaximum 255 substitute False
            if v["character_stats"]:
                for row in v["character_stats"][:5]:
                    text (row["label"] + "  " + str(row["value"])) size 20 color "#d2c6a9" substitute False
                if not v["scenario"]["currency_label"]:
                    text ("金币  " + str(v["player"]["attributes"].get("coins", 0))) size 20 color "#d2c6a9"
            elif v["scenario"]["show_stats"]:
                text ("生命  " + str(v["stats"]["health"]) + " / " + str(v["stats"]["max_health"])) size 20 color "#d2c6a9"
                bar value StaticValue(v["stats"]["health"], v["stats"]["max_health"]) xsize 245 ysize 8
                text ("法力  " + str(v["stats"]["mana"]) + " / " + str(v["stats"]["max_mana"])) size 20 color "#b7cce1"
                bar value StaticValue(v["stats"]["mana"], v["stats"]["max_mana"]) xsize 245 ysize 8 left_bar Solid("#759abc")
                text ("攻击  " + str(v["stats"]["attack"]) + "     防御  " + str(v["stats"]["defense"])) size 20 color "#d2c6a9"
                text ("法术强度  " + str(v["stats"]["magic_attack"])) size 20 color "#b7cce1"
                if not v["scenario"]["currency_label"]:
                    text ("金币  " + str(v["player"]["attributes"].get("coins", 0))) size 20 color "#d2c6a9"
                text ("荣誉  " + str(v["player"]["attributes"].get("honor", 0))) size 20 color "#d2c6a9"
            if v["scenario"]["currency_label"]:
                text ("钱包  " + str(v["player"]["attributes"].get("coins", 0)) + " " + v["scenario"]["currency_label"]) size 20 color "#d2c6a9" substitute False
            add Solid("#a68c5144") ysize 1
            text v["location"]["name"] size 21 substitute False
            if v["clock"]["curfew"] and not v["clock"]["at_home"]:
                if v["clock"]["return_minutes"] is None:
                    text "暂无开放的归途" style "small_note"
                else:
                    text ("归途约 " + str(v["clock"]["return_minutes"]) + " 分钟") style "small_note"
            null height 2
            vbox:
                spacing 16
                textbutton "背包" xfill True action Show("tale_inventory")
                textbutton "任务" xfill True action Show("tale_quests")
                textbutton "地图" xfill True action Show("tale_map")

    vbox:
        xpos 380 ypos 145 spacing 14
        text v["location"]["name"] size 40 color "#efe2c5" substitute False
        add Solid("#b99b62") xsize 68 ysize 2
    vbox:
        xpos 1170 ypos 145 spacing 12
        for npc_id in v["present_npcs"]:
            hbox:
                spacing 8
                textbutton tale.session.engine.name(npc_id) text_size 22 action [Function(tale.open_chat, npc_id), Show("tale_chat", npc_id=npc_id)] sensitive not tale.busy
                if tale.session.engine.entities[npc_id].get("shop"):
                    textbutton "交易" text_size 19 padding (12,12) action Show("tale_shop", npc_id=npc_id) sensitive not tale.busy
                if tale.session.engine.entities[npc_id].get("lessons"):
                    textbutton "学习" text_size 19 padding (10,12) action Show("tale_lessons", npc_id=npc_id) sensitive not tale.busy
        for npc_id, reason in v["locked_npcs"].items():
            vbox:
                spacing 3
                textbutton tale.session.engine.name(npc_id) text_size 22 sensitive False
                text reason size 16 color "#e4b38b" xmaximum 330 substitute False

    if v["enemies"]:
        hbox:
            xpos 380 ypos 250 spacing 15
            for enemy in v["enemies"]:
                if not v["combat"] or enemy["id"] == v["combat"]["enemy"]:
                    frame:
                        xsize (520 if v["combat"] else 245) ysize 203 padding (12,14) background Solid("#19251fea")
                        hbox:
                            spacing 10
                            $ slime_art = tale.resource_file("monsters", enemy.get("sprite", "slime"))
                            if slime_art:
                                add slime_art xsize (200 if v["combat"] else 60) ysize 165 fit "contain"
                            else:
                                text "●" size 58 color {"fire":"#d9825b","water":"#6faecf","ice":"#b7dbe1","lightning":"#a88bc8"}.get(enemy.get("element"), "#8ac66c")
                            vbox:
                                spacing 8
                                text enemy["name"] size 24 substitute False
                                text ("生命 " + str(enemy["health"]) + " / " + str(enemy["max_health"])) size 18
                                text ("攻击 " + str(enemy["attack"]) + "  防御 " + str(enemy["defense"])) size 16
                                if enemy.get("defeated"):
                                    text "已击败" color "#a8bd85" size 20
                                elif v["combat"]:
                                    text ("第 " + str(v["combat"]["round"] + 1) + " 回合") size 20 color "#d4b87d"
                                elif not v["clock"]["night"]:
                                    textbutton "挑战" action Function(tale_action, "combat.start." + enemy["id"]) sensitive not tale.busy

    if v["clock"]["night"] and v["clock"]["curfew"]:
        frame:
            xpos 380 ypos 250 xsize 690 padding (20,15) background Solid("#1b211ee8")
            text ("夜深了，回家歇息吧。" if not v["clock"]["at_home"] else "灯火渐暗，可以歇息了。") color "#d7bd87" size 22

    frame:
        xpos 376 ypos 470 xsize 1036 ysize 204 padding (24,18)
        background Solid("#19201ce8")
        viewport:
            mousewheel True draggable True scrollbars "vertical" yadjustment history_scroll yinitial 1.0
            vbox:
                spacing 13
                if not v["scenario"]["started"]:
                    text v["scenario"]["intro"] size 23 color "#dfd7c3" substitute False
                for line in world_lines:
                    text line["text"] size 21 xmaximum 950 color "#dfd7c3" substitute False

    frame:
        xpos 376 ypos 694 xsize 1036 ysize 178 padding (22,18)
        background Solid("#171d1aed")
        vbox:
            spacing 15
            if v["scenario"]["ended"]:
                text v["scenario"]["ending_title"] size 30 color "#e7cf9e" substitute False
                hbox:
                    spacing 12
                    if v["scenario"]["risk_checkpoint"]:
                        textbutton "回到危险前" action [Function(tale.load_before_risk), Function(tale_sync_audio)] sensitive not tale.busy
                    textbutton "读取手动存档" action Function(tale_load) sensitive not tale.busy
            elif v["scenario"]["risk_warning"]:
                text v["scenario"]["risk_warning"] size 21 color "#e7b58d" xmaximum 950 substitute False
                hbox:
                    spacing 12
                    textbutton "留在外面" action Function(tale.resolve_risk, False) sensitive not tale.busy
                    textbutton "确认冒险" action Function(tale.resolve_risk, True) sensitive not tale.busy
            else:
                hbox:
                    spacing 14
                    button:
                        xsize 800 ysize 54 padding (14,10) background Solid("#30352c")
                        action world_input.Enable()
                        input value world_input copypaste True length 2000 xmaximum 770 action Function(tale.submit)
                    textbutton "行动" action Function(tale.submit) sensitive not tale.busy
                hbox:
                    spacing 10
                    for action in v["actions"]:
                        if (action["intent"] in ("sleep", "wait", "wait_period")
                                or (v["combat"] and action["id"].startswith("combat.") and not action["id"].startswith(("combat.cast.", "combat.use.")))):
                            vbox:
                                spacing 0
                                textbutton action["name"] text_size 17 padding (13,9) action Function(tale_action, action["id"]) sensitive (not tale.busy and not action["locked_reason"])
                                if action["estimated_minutes"]:
                                    text (str(action["estimated_minutes"]) + " 分钟 · " + action["arrival_label"]) size 14 color "#b9bda8" xalign 0.5 substitute False
                    if v["combat"]:
                        textbutton "法术" text_size 17 action Show("tale_magic")
                        textbutton "药水" text_size 17 action Show("tale_inventory", initial_category="misc")
    if tale.error:
        text tale.error xpos 388 ypos 420 size 17 color "#e4b38b" xmaximum 1000 substitute False

screen tale_settings():
    modal True
    zorder 50
    default address_input = FieldInputValue(tale.settings, "base_url", default=False)
    default key_input = FieldInputValue(tale.settings, "api_key", default=False)
    default model_input = FieldInputValue(tale.settings, "model", default=False)
    default archive_input = FieldInputValue(tale, "archive_path", default=False)
    if os.environ.get("TALESTATE_UI_CHECK"):
        timer 0.6 action [Function(renpy.screenshot, os.environ["TALESTATE_UI_CHECK"] + ".settings.png"), Quit(confirm=False)]
    add Solid("#030b12cc")
    frame:
        xalign 0.5 yalign 0.5 xsize 900 ysize 730 padding (36,28)
        vbox:
            spacing 17
            hbox:
                xfill True
                text "设置 / 模型与世界" size 30 color "#d4b87d"
                textbutton "关闭" xalign 1.0 action Hide("tale_settings")
            viewport:
                ysize 570 mousewheel True scrollbars "vertical"
                vbox:
                    spacing 14
                    text "模型 API" style "section_title"
                    text "API 地址" style "small_note"
                    button:
                        action address_input.Enable()
                        xfill True padding (12,8) background Solid("#203943")
                        input value address_input copypaste True
                    hbox:
                        spacing 20
                        vbox:
                            spacing 8
                            text "API Key（仅本次内存）" style "small_note"
                            button:
                                action key_input.Enable()
                                xsize 395 padding (12,8) background Solid("#203943")
                                input value key_input mask "*" copypaste True
                        vbox:
                            spacing 8
                            text "模型名称" style "small_note"
                            button:
                                action model_input.Enable()
                                xsize 395 padding (12,8) background Solid("#203943")
                                input value model_input copypaste True
                    hbox:
                        spacing 12
                        textbutton "应用配置" action Function(tale.apply_settings) sensitive not tale.busy
                        text "人物对话、接取和交付需要 AI；步行可直接点选。" style "small_note" yalign 0.5
                    add Solid("#58716b55") ysize 1
                    text "世界与进度" style "section_title"
                    hbox:
                        spacing 12
                        textbutton "保存进度" action Function(tale.save) sensitive not tale.busy
                        textbutton "继续游戏" action Function(tale_load) sensitive not tale.busy
                        textbutton "退出游戏" action Quit(confirm=False) sensitive not tale.busy
                    text "独立存档（含世界、人物记忆和专属素材）" style "small_note"
                    for folder, info in tale.saved_games():
                        textbutton (info["title"] + " / " + info["save_id"]) action [Function(tale.open_save, folder), Function(tale_sync_audio)] sensitive not tale.busy
                    hbox:
                        spacing 12
                        textbutton "导出当前存档 ZIP" action Function(tale.export_archive) sensitive not tale.busy
                        textbutton "打开存档文件夹" action OpenDirectory(str(tale.session.session_dir)) sensitive not tale.busy
                    text "导入 ZIP：粘贴压缩包完整路径" style "small_note"
                    button:
                        action archive_input.Enable()
                        xfill True padding (12,8) background Solid("#203943")
                        input value archive_input copypaste True
                    textbutton "导入并打开存档" action [Function(tale.import_archive), Function(tale_sync_audio)] sensitive not tale.busy
                    text "切换世界会开始新旅途，请先保存当前进度。" style "small_note"
                    hbox:
                        spacing 10
                        for path in tale.worlds:
                            textbutton path.parent.name action [Function(tale.start, str(path)), Function(tale_sync_audio), Hide("tale_settings")] sensitive not tale.busy
                    text "音乐音量" style "small_note"
                    bar value Preference("music volume") style "bar" xmaximum 780
                    if tale.session:
                        text "[tale.status!q]" size 18 color "#d4b87d" xmaximum 810

screen tale_memory(npc_id):
    modal True
    zorder 80
    $ memory = tale.memory(npc_id)
    add Solid("#030b12bb")
    frame:
        xalign 0.5 yalign 0.5 xsize 780 ysize 640
        vbox:
            spacing 17
            text "[tale.session.engine.name(npc_id)!q] / 记忆" size 28 color "#d4b87d"
            text "这名人物亲历的事件与交谈记录，随本局进度保存。" style "small_note"
            viewport:
                ysize 440 mousewheel True draggable True scrollbars "vertical"
                vbox:
                    spacing 12
                    text memory["profile"] substitute False
                    if memory.get("daily_state", {}).get("activity"):
                        text "近况" style "section_title"
                        text memory["daily_state"]["activity"] size 20 substitute False
                    for plan in memory.get("plans", []):
                        text (("已办妥：" if plan["status"] == "completed" else "计划：") + plan["text"]) size 18 substitute False
                    if memory.get("notes"):
                        text "记在心里的事" style "section_title"
                        for note in memory["notes"]:
                            text note["text"] size 18 substitute False
                    for field, value in memory.get("settings", {}).items():
                        if field != "profile":
                            text (field + "：" + value) size 18 substitute False
                    text "设定调整记录" style "section_title"
                    for decision in memory.get("setting_decisions", [])[-6:]:
                        text (("接受" if decision["decision"] == "accept" else "拒绝") + "：" + decision["reason"]) size 18 substitute False
                    text "初始认知（旅途开始时）" style "section_title"
                    for row in memory["known"]:
                        text tale.known_text(row) size 19 substitute False
                    text ("亲历事件 " + str(len(memory["observations"])) + " 条") style "small_note"
                    for event in memory["observations"][-12:]:
                        text (event["event_id"] + " / " + str(event["minute"]) + " 分钟") style "small_note"
                        text tale.memory_event_text(event) size 19 substitute False
            textbutton "返回旅途" action Hide("tale_memory") xalign 1.0


screen tale_chat(npc_id):
    tag npc_chat
    modal True
    zorder 60
    default chat_scroll = ui.adjustment(ranged=partial(tale_chat_ranged, npc_id))
    default chat_input = DictInputValue(tale.chat_inputs, npc_id, default=False)
    $ messages = tale.chat_history(npc_id)
    $ current = npc_id in tale.view()["present_npcs"]
    $ portrait_key = npc_id + "." + tale.portrait_expression(npc_id)
    $ portrait_file = tale.resource_file("portraits", portrait_key) or tale.resource_file("portraits", npc_id + ".neutral")
    on "show" action [chat_input.Enable(), Function(chat_scroll.change, chat_scroll.range)]
    on "hide" action chat_input.Disable()
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action [chat_input.Disable(), Hide("tale_chat")]
    add Solid("#090c0bc9")
    frame:
        xalign 0.5 yalign 0.5 xsize 1260 ysize 804 padding (0,0)
        background Solid("#20251ff5")
        add Solid("#ab8f5644") ypos 77 ysize 1
        text tale.session.engine.name(npc_id) xpos 32 ypos 25 size 31 color "#e7d7af" substitute False
        if tale.npc_activity(npc_id):
            text tale.npc_activity(npc_id) xpos 340 ypos 28 size 17 color "#b7b19a" xmaximum 650 substitute False
        textbutton "手记" xpos 1040 ypos 20 action Show("tale_memory", npc_id=npc_id)
        if tale.session.engine.entities[npc_id].get("shop"):
            textbutton "商店" xpos 935 ypos 20 action Show("tale_shop", npc_id=npc_id) sensitive not tale.busy
        textbutton "离开" xpos 1140 ypos 20 action [chat_input.Disable(), Hide("tale_chat")]

        frame:
            xpos 24 ypos 105 xsize 294 ysize 654 padding (10,10)
            background Solid("#151b1844")
            if portrait_file:
                add portrait_file xalign 0.5 yalign 1.0 xsize 274 ysize 610 fit "contain"
            elif tale.session.engine.entities[npc_id].get("shop"):
                vbox:
                    spacing 20
                    text "在售货物" size 24 color "#d4b87d"
                    for goods in tale.shop_stock(npc_id):
                        text (goods["name"] + " · " + str(goods["price"]) + " 金币") size 21 substitute False
        frame:
            xpos 340 ypos 102 xsize 888 ysize 457 padding (22,18)
            background Solid("#131a1666")
            viewport:
                ysize 421 mousewheel True draggable True scrollbars "vertical" yadjustment chat_scroll
                vbox:
                    spacing 12
                    for line in messages:
                        text line["speaker"] size 17 color "#bda671" substitute False
                        text line["text"] size 22 xmaximum 825 substitute False
        if tale.busy:
            text "…" xpos 362 ypos 572 size 22 color "#c4b27f"
        elif tale.error:
            text tale.error xpos 354 ypos 570 size 17 xmaximum 850 color "#e4b38b" substitute False
        elif not current:
            text "对方已经离开了。" xpos 354 ypos 574 style "small_note"

        button:
            xpos 340 ypos 614 xsize 756 ysize 132 padding (16,12)
            action chat_input.Enable()
            background Solid("#343a2e")
            hover_background Solid("#3a4133")
            viewport:
                ysize 106 mousewheel True
                input id "npc_editor" value chat_input copypaste True multiline True length 4000 xmaximum 710 size 22 action Function(tale.chat, npc_id)
        textbutton "发送" xpos 1110 ypos 650 xsize 118 action [Function(tale.chat, npc_id), chat_input.Enable()] sensitive (current and not tale.busy)
        text "Enter 发送   Shift+Enter 换行" xpos 348 ypos 762 size 15 color "#969883"

screen tale_quests():
    modal True
    zorder 75
    default status = "active"
    $ quests = [row for row in tale.view()["quests"] if row["status"] == status]
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action Hide("tale_quests")
    add Solid("#080c0bce")
    frame:
        xalign 0.5 yalign 0.5 xsize 1140 ysize 740 padding (30,24) background Solid("#20271ff9")
        vbox:
            spacing 22
            hbox:
                xfill True
                text "任务" size 32 color "#e7d7af"
                textbutton "关闭" xalign 1.0 action Hide("tale_quests")
            hbox:
                spacing 16
                textbutton "未完成" action SetScreenVariable("status", "active") selected status == "active"
                textbutton "已完成" action SetScreenVariable("status", "completed") selected status == "completed"
                textbutton "未达成" action SetScreenVariable("status", "failed") selected status == "failed"
            viewport:
                ysize 540 mousewheel True draggable True scrollbars "vertical"
                vbox:
                    spacing 18
                    for giver in dict.fromkeys(row["giver_name"] for row in quests):
                        text ("委托人：" + giver) size 23 color "#c9ae78" substitute False
                        for quest in quests:
                            if quest["giver_name"] == giver:
                                frame:
                                    xsize 1040 padding (20,18) background Solid("#30392de8")
                                    vbox:
                                        spacing 7
                                        text quest["title"] size 24 xmaximum 985 substitute False
                                        if quest["deadline"]:
                                            text (("已逾期 · " if quest["overdue"] else "") + "期限 " + quest["deadline"]) size 19 color ("#e2ad89" if quest["overdue"] else "#c9ae78") substitute False
                                        if status == "active" and quest["description"] and quest["description"] != quest["title"]:
                                            text quest["description"] size 19 color "#d7d5c7" xmaximum 985 substitute False
                                        if status == "failed":
                                            text ("已向委托人说明。" if quest["disclosed"] else quest["description"]) size 19 color "#e2ad89" xmaximum 985 substitute False
                                        if quest["closing"]:
                                            text quest["closing"] size 19 color "#d7d5c7" xmaximum 985 substitute False

init python:
    class TaleMapOverlay(renpy.Displayable):
        def __init__(self, routes, border, points, current):
            super().__init__()
            self.routes = routes
            self.border = border
            self.points = points
            self.current = current

        def render(self, width, height, st, at):
            result = renpy.Render(width, height)
            canvas = result.canvas()

            def pixel(point):
                return int(point[0] * width), int(point[1] * height)

            for a, b in zip(self.border, self.border[1:]):
                x1, y1 = pixel(a)
                x2, y2 = pixel(b)
                span = max(abs(x2 - x1), abs(y2 - y1))
                for offset in range(0, span, 10):
                    end = min(offset + 5, span)
                    p = (x1 + (x2 - x1) * offset // span, y1 + (y2 - y1) * offset // span)
                    q = (x1 + (x2 - x1) * end // span, y1 + (y2 - y1) * end // span)
                    canvas.line((96, 56, 49, 220), p, q, 2)

            for path, selected in sorted(self.routes, key=lambda row: row[1]):
                positions = [pixel(point) for point in path]
                canvas.lines((249, 234, 194, 230), False, positions, 5 if selected else 4)
                canvas.lines((147, 75, 29, 255) if selected else (40, 105, 108, 220),
                             False, positions, 3 if selected else 2)

            for point in self.points:
                center = pixel((point["x"], point["y"]))
                active = point["id"] == self.current
                canvas.circle((252, 238, 203, 255), center, 7 if active else 5)
                canvas.circle((142, 74, 35, 255) if active else (21, 70, 74, 255), center, 5 if active else 3)
            return result

screen tale_map():
    modal True
    zorder 75
    default selected = tale.map_destination or tale.view()["location"]["id"]
    default route_index = 0
    default transport_mode = tale.map_transport_mode
    $ v = tale.view()
    $ points = tale.map_points(v)
    $ map_art = tale.resource_file("maps", "region")
    $ map_style = tale.resource("maps", "region")
    $ annotated = not map_art or map_style.get("draw_routes", False)
    $ destination = next((row for row in points if row["id"] == selected), points[0])
    $ current_pick = destination["id"]
    $ has_transport = len(v["map"]["modes"]) > 1
    $ currency = v["scenario"]["currency_label"] or "金币"
    $ travel = next((a for a in v["actions"] if a.get("travel_mode") == transport_mode and a["target"] == current_pick), None)
    $ previews = tale.map_preview(v, current_pick, transport_mode) if annotated or has_transport else []
    $ preview = previews[min(route_index, len(previews) - 1)] if previews else None
    $ map_labels = {point["id"]: point["map_label"] for point in points}
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action Hide("tale_map")
    add Solid("#080c0bce")
    frame:
        xalign 0.5 yalign 0.5 xsize 1280 ysize 760 padding (28,24) background Solid("#20271ff9")
        vbox:
            spacing 24
            hbox:
                xfill True
                text v["scenario"]["map_title"] size 32 color "#e7d7af"
                textbutton "关闭" xalign 1.0 action Hide("tale_map")
            hbox:
                spacing 22
                fixed:
                    xsize 900 ysize 506
                    if map_art:
                        add map_art xsize 900 ysize 506 fit ("fill" if annotated else "cover")
                    else:
                        add Solid("#b1a27b")
                    if annotated:
                        add TaleMapOverlay(tale.map_paths(v, points, preview["path"] if preview else []), map_style.get("border", []), points, v["location"]["id"]) xsize 900 ysize 506
                        for label in map_style.get("labels", []):
                            text label["name"] xpos int(label["x"] * 900) ypos int(label["y"] * 506) anchor (0.5, 0.5) size label.get("size", 19) color label.get("color", "#493629") outlines [(1, "#f4ead1", 0, 0)] substitute False
                    for point in points:
                        if annotated:
                            textbutton point["map_label"]:
                                xpos int(point["x"] * 900) ypos int(point["y"] * 506) yoffset -7 anchor (0.5, 1.0)
                                text_size 15 text_color "#fbefd6" text_selected_color "#fff8e4"
                                background Solid("#6d3b24" if point["id"] == v["location"]["id"] else "#203f42e8")
                                selected_background Solid("#315f60")
                                hover_background Solid("#407578")
                                padding (7,4)
                                selected current_pick == point["id"]
                                action [SetScreenVariable("selected", point["id"]), SetScreenVariable("route_index", 0), SetField(tale, "map_destination", point["id"]), SetField(tale, "map_plan", [])]
                        else:
                            textbutton point.get("map_label", point["name"]):
                                xpos int(point["x"] * 900) ypos int(point["y"] * 506) anchor (0.5,0.5)
                                text_size (15 if v["scenario"]["choices"] else 22) text_color ("#fff2c7" if point["id"] == v["location"]["id"] else "#f0e6ca")
                                background Solid("#72643ced" if point["id"] == v["location"]["id"] else "#28362df2")
                                padding (14,10)
                                selected current_pick == point["id"]
                                action SetScreenVariable("selected", point["id"])
                vbox:
                    xsize 290 spacing 12
                    text ("当前位置：" + v["location"]["name"]) size 23 color "#d4b87d" substitute False
                    text destination["name"] size 28 substitute False
                    if has_transport:
                        hbox:
                            spacing 5
                            for mode, method in v["map"]["modes"].items():
                                textbutton method["label"] text_size 16 padding (9,7) selected transport_mode == mode:
                                    action [SetScreenVariable("transport_mode", mode), SetScreenVariable("route_index", 0), SetField(tale, "map_transport_mode", mode), SetField(tale, "map_plan", [])]
                    if current_pick == v["location"]["id"]:
                        text "你在这里。" size 20 color "#b9bda8"
                    elif preview:
                        if len(previews) > 1:
                            hbox:
                                spacing 8
                                textbutton "路线一" text_size 16 selected route_index == 0 action SetScreenVariable("route_index", 0)
                                textbutton "路线二" text_size 16 selected route_index == 1 action SetScreenVariable("route_index", 1)
                        text ("约 " + str(preview["minutes"]) + " 分钟 / " + str(len(preview["path"]) - 1) + " 段") size 19 color "#ddbe8d"
                        text ("预计 " + preview["arrival_label"]) size 17 color "#b9bda8" substitute False
                        if has_transport:
                            text ("全程 " + str(preview["cost"]) + " " + currency + "，本段 " + str(preview["first_cost"]) + " " + currency) size 17 color "#ddbe8d" substitute False
                        text (" / ".join(map_labels[step] for step in preview["path"][1:])) size 16 color "#b9bda8" xmaximum 265 substitute False
                        if preview["shortfall"]:
                            text ("全程还差 " + str(preview["shortfall"]) + " " + currency + "。") size 17 color "#e4b38b" substitute False
                        textbutton ("先去" + map_labels[preview["path"][1]]) text_size 19 action [SetField(tale, "map_plan", preview["path"][1:]), Function(tale_action, preview["first_action"]), Hide("tale_map")] sensitive (not tale.busy and bool(preview["first_action"]) and not preview["shortfall"])
                    elif travel:
                        text (str(travel["distance_km"]) + " 公里 / " + str(travel["estimated_minutes"]) + " 分钟") size 20
                        text ("预计 " + travel["arrival_label"]) size 17 color "#b9bda8" substitute False
                        textbutton "前往这里" action [Function(tale_action, travel["id"]), Hide("tale_map")] sensitive not tale.busy
                    elif v["combat"]:
                        text "战斗中无法移动。" size 19 color "#b9bda8"
                    elif v["clock"]["night"] and v["clock"]["curfew"]:
                        text "夜深了，只能沿路返家。" size 19 color "#b9bda8" xmaximum 270
                    elif v["map"]["modes"][transport_mode].get("vehicle") and v["map"]["vehicle_location"] != v["location"]["id"]:
                        text ("车辆停在 " + map_labels.get(v["map"]["vehicle_location"], "其他地点") + "。") size 19 color "#b9bda8" xmaximum 270 substitute False
                    elif has_transport:
                        text "这里没有可用的这种交通线路。可以换一种方式试试。" size 19 color "#b9bda8" xmaximum 270
                    else:
                        text "沿相连的道路逐站前往。" size 19 color "#b9bda8" xmaximum 270
                    null height 5
                    text "道路" size 22 color "#d4b87d"
                    viewport:
                        ysize (92 if has_transport else 128 if preview else 245) mousewheel True draggable True scrollbars "vertical"
                        vbox:
                            spacing 8
                            for route in v["map"]["routes"]:
                                if current_pick in (route["from"], route["to"]):
                                    $ endpoint = route["to"] if route["from"] == current_pick else route["from"]
                                    if transport_mode in route["options"]:
                                        text (tale.session.engine.name(endpoint) + " / " + str(route["options"][transport_mode]["minutes"]) + " 分钟") size 17 color "#b9bda8" xmaximum 245 substitute False
            if annotated:
                hbox:
                    spacing 22
                    text "橙色圆点 当前位置" size 17 color "#e2b681"
                    text "青线 开放道路" size 17 color "#afcebf"
                    text "棕色实线 规划路线" size 17 color "#ddbe8d"
                    if map_style.get("border"):
                        text "棕色虚线 州界示意" size 17 color "#c5a28b"
                    text "地图示意 / 游戏内用时" size 17 color "#b9bda8"
            else:
                text "亮色标记是当前位置，点击地点查看路线。" size 18 color "#b9bda8"

transform tale_sleep_shade:
    alpha 0.0
    linear 0.35 alpha 1.0
    pause 0.25
    linear 0.75 alpha 0.8

transform tale_dawn_light:
    alpha 0.0
    pause 0.55
    linear 0.75 alpha 0.55

screen tale_sleep():
    modal True
    zorder 100
    if tale.sleep_job is not None:
        timer 0.2 repeat True modal True action Function(tale_tick)
    add Solid("#080b0bf2") at tale_sleep_shade
    add Solid("#f0b86a32") at tale_dawn_light
    vbox:
        $ period = tale.sleep_job.local_rest.period if tale.sleep_job else "morning"
        $ transition_title = {"morning": "一夜好眠", "afternoon": "转眼已是午后", "night": "天色渐暗"}[period]
        $ skip_title = {"morning": "快进到早晨", "afternoon": "快进到午后", "night": "快进到夜晚"}[period]
        xalign 0.5 yalign 0.5 spacing 24
        text transition_title size 40 color "#e7d7af" xalign 0.5
        if tale.sleep_job and not tale.sleep_job.result.done():
            text ("正在等待见闻……" if tale.sleep_waiting else "你可以等一会儿，也可以直接继续。") size 23 color "#e1dac5" xalign 0.5
        hbox:
            xalign 0.5 spacing 16
            textbutton "等待" action SetField(tale, "sleep_waiting", True) sensitive not tale.sleep_waiting
            textbutton skip_title action Function(tale.fast_forward_sleep)

screen tale_inventory(initial_category="quest"):
    modal True
    zorder 75
    default category = initial_category
    $ v = tale.view()
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action Hide("tale_inventory")
    add Solid("#080c0bce")
    frame:
        xalign 0.5 yalign 0.5 xsize 1180 ysize 760 padding (30,24) background Solid("#20271ff9")
        vbox:
            spacing 22
            hbox:
                xfill True
                text ("背包与装备" if v["scenario"]["show_equipment"] else "背包") size 32 color "#e7d7af"
                textbutton "关闭" xalign 1.0 action Hide("tale_inventory")
            hbox:
                spacing 14
                for key, title in [("quest", "任务物品"), ("misc", "日常杂物"), ("equipment", "装备物品")]:
                    if key != "equipment" or v["scenario"]["show_equipment"]:
                        textbutton title action SetScreenVariable("category", key) selected category == key
            hbox:
                spacing 32
                viewport:
                    xsize 755 ysize 515 mousewheel True draggable True scrollbars "vertical"
                    vbox:
                        spacing 14
                        for item in v["inventory"]:
                            if item["category"] == category:
                                frame:
                                    xsize 730 padding (18,14) background Solid("#30392de8")
                                    vbox:
                                        spacing 10
                                        text (item["name"] + ("（已装备）" if item["equipped"] else "")) size 23 substitute False
                                        if item.get("description"):
                                            text item["description"] size 18 xmaximum 685 color "#b9bda8" substitute False
                                        if item.get("slot"):
                                            hbox:
                                                spacing 16
                                                text ("攻击 +" + str(item.get("bonuses", {}).get("attack", 0)) + "  防御 +" + str(item.get("bonuses", {}).get("defense", 0)) + "  法术 +" + str(item.get("bonuses", {}).get("magic_attack", 0))) size 18 yalign 0.5
                                                textbutton ("卸下" if item["equipped"] else "装备") action Function(tale.equip, item["id"], item["equipped"]) sensitive not tale.busy and not v["combat"]
                                        if item.get("consumable"):
                                            textbutton "使用" action Function(tale.use_item, item["id"]) sensitive item["usable"] and not tale.busy
                                        elif item["errand_usable"]:
                                            textbutton "在此使用" action Function(tale.use_item, item["id"]) sensitive not tale.busy
                vbox:
                    xsize 300 spacing 20
                    if v["character_stats"] or v["scenario"]["show_stats"]:
                        text "角色属性" size 25 color "#d4b87d"
                    if v["character_stats"]:
                        viewport:
                            ysize 210 xfill True mousewheel True draggable True scrollbars "vertical"
                            vbox:
                                spacing 12
                                for row in v["character_stats"]:
                                    text (row["label"] + "  " + str(row["value"])) size 22 substitute False
                    elif v["scenario"]["show_stats"]:
                        text ("生命  " + str(v["stats"]["health"]) + " / " + str(v["stats"]["max_health"])) size 22
                        if v["scenario"]["show_magic"]:
                            text ("法力  " + str(v["stats"]["mana"]) + " / " + str(v["stats"]["max_mana"])) size 22 color "#b7cce1"
                            text ("法术强度  " + str(v["stats"]["magic_attack"])) size 22 color "#b7cce1"
                        if v["scenario"]["show_equipment"]:
                            text ("攻击  " + str(v["stats"]["attack"])) size 22
                            text ("防御  " + str(v["stats"]["defense"])) size 22
                    if v["scenario"]["show_magic"]:
                        textbutton "已学法术" action Show("tale_magic")
                    if v["scenario"]["show_equipment"]:
                        for slot, title in [("weapon", "武器"), ("offhand", "副手"), ("body", "护甲")]:
                            text (title + "：" + tale.session.engine.name(v["equipment"][slot]) if slot in v["equipment"] else title + "：未装备") size 20 substitute False
                    if tale.error:
                        text tale.error size 17 color "#e4b38b" xmaximum 280 substitute False

screen tale_magic():
    modal True
    zorder 85
    $ v = tale.view()
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action Hide("tale_magic")
    add Solid("#080c0bce")
    frame:
        xalign 0.5 yalign 0.5 xsize 1200 ysize 740 padding (30,24) background Solid("#20271ff9")
        vbox:
            spacing 24
            hbox:
                xfill True
                text "法术" size 32 color "#d3dfee"
                textbutton "关闭" xalign 1.0 action Hide("tale_magic")
            text ("法力 " + str(v["stats"]["mana"]) + " / " + str(v["stats"]["max_mana"]) + "     法术强度 " + str(v["stats"]["magic_attack"])) size 22 color "#b7cce1"
            hbox:
                spacing 28
                viewport:
                    xsize 700 ysize 510 mousewheel True scrollbars "vertical"
                    vbox:
                        spacing 16
                        if not v["spells"]:
                            text "尚未掌握法术，可以向村庄的伊莲娜学习。" size 22 xmaximum 660
                        for spell in v["spells"]:
                            frame:
                                xsize 675 padding (18,16) background Solid("#30392de8")
                                hbox:
                                    spacing 24
                                    vbox:
                                        xsize 430 spacing 10
                                        text (spell["name"] + " / " + tale.element_name(spell["element"]) + "系") size 24 substitute False
                                        text ("消耗 " + str(spell["mana_cost"]) + " 点法力") size 20 color "#b7cce1"
                                    textbutton "施放" action [Function(tale.perform, "combat.cast." + spell["id"]), Hide("tale_magic")] sensitive bool(v["combat"]) and v["stats"]["mana"] >= spell["mana_cost"] and not tale.busy
                vbox:
                    xsize 385 spacing 17
                    text "元素反应" size 25 color "#d4b87d"
                    text "水击火：蒸发 ×2\n火击水：蒸发 ×1.5" size 21
                    text "火击冰：融化 ×2\n冰击火：融化 ×1.5" size 21
                    text "水 + 冰：冻结，跳过一次反击；间隔一回合才能再次冻结。" size 20 xmaximum 375
                    text "水 + 雷：感电，额外4伤害\n火 + 雷：超载，额外6伤害" size 20
                    text "冰 + 雷：超导，随后两回合物理伤害提高50%。" size 20 xmaximum 375
                    text "同元素仅造成25%伤害。史莱姆自带元素，不会因反应消失。" size 19 color "#b9bda8" xmaximum 375

screen tale_lessons(npc_id):
    modal True
    zorder 80
    $ v = tale.view()
    $ courses = tale.lessons(npc_id)
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action Hide("tale_lessons")
    add Solid("#080c0bce")
    frame:
        xalign 0.5 yalign 0.5 xsize 1080 ysize 740 padding (30,24) background Solid("#20271ff9")
        vbox:
            spacing 24
            hbox:
                xfill True
                text (tale.session.engine.name(npc_id) + "的课堂") size 30 color "#d3dfee" substitute False
                textbutton "关闭" xalign 1.0 action Hide("tale_lessons")
            text "学习基础法术后，可在战斗中消耗法力施放。每门课约十分钟。" size 21 color "#b9bda8"
            viewport:
                ysize 530 mousewheel True scrollbars "vertical"
                vbox:
                    spacing 16
                    for course in courses:
                        frame:
                            xsize 980 padding (20,18) background Solid("#30392de8")
                            hbox:
                                spacing 30
                                vbox:
                                    xsize 690 spacing 10
                                    text (course["name"] + " / " + tale.element_name(course["element"]) + "系") size 24 substitute False
                                    text ("消耗法力 " + str(course["mana_cost"]) + ("；基础课程免费" if course["price"] == 0 else "；学费 " + str(course["price"]) + " 金币")) size 20 color "#b7cce1"
                                textbutton ("已掌握" if course["learned"] else "学习") action Function(tale.learn, npc_id, course["id"]) sensitive not course["learned"] and npc_id in v["present_npcs"] and not tale.busy and v["player"]["attributes"].get("coins", 0) >= course["price"]
            if tale.error:
                text tale.error size 18 color "#e4b38b" substitute False

screen tale_shop(npc_id):
    modal True
    zorder 80
    $ v = tale.view()
    $ stock = tale.shop_stock(npc_id)
    $ coins = v["player"]["attributes"].get("coins", 0)
    timer 0.2 repeat True action Function(tale_tick)
    key "game_menu" action Hide("tale_shop")
    add Solid("#080c0bce")
    frame:
        xalign 0.5 yalign 0.5 xsize 1120 ysize 750 padding (30,24) background Solid("#20271ff9")
        vbox:
            spacing 22
            hbox:
                xfill True
                text (tale.session.engine.name(npc_id) + "的商店") size 32 color "#e7d7af" substitute False
                textbutton "关闭" xalign 1.0 action Hide("tale_shop")
            text ("持有金币  " + str(coins)) size 23 color "#d4b87d"
            viewport:
                ysize 490 mousewheel True draggable True scrollbars "vertical"
                vbox:
                    spacing 13
                    for goods in stock:
                        frame:
                            xsize 1030 padding (18,14) background Solid("#30392de8")
                            hbox:
                                spacing 24
                                vbox:
                                    xsize 720 spacing 8
                                    text goods["name"] size 25 substitute False
                                    text goods["description"] size 18 color "#b9bda8" xmaximum 700 substitute False
                                vbox:
                                    spacing 8
                                    text (str(goods["price"]) + " 金币") size 23 color "#d4b87d"
                                    textbutton "购买" action Function(tale.buy, npc_id, goods["id"]) sensitive (not tale.busy and coins >= goods["price"] and npc_id in v["present_npcs"])
            if tale.error:
                text tale.error size 18 color "#e4b38b" xmaximum 1020 substitute False
