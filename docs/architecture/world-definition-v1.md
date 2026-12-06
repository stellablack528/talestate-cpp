# 世界生成器与运行时接口 v1

当前世界 format 仍为 world-definition/v1，样例 lighthouse 的 revision 为 2。生成器编写内容，运行时执行真实进展，Ren'Py 展示会话；单人优先。

## 文件布局

源模板 worlds/<world_id>/ 下包含 world.json、npcs/<npc_id>.json、media/manifest.json 及媒体。每局复制到项目内 userdata/saves/<save_id>/world/，实际记忆在同存档 npcs/，session.json 是完整会话真相；NPC 文件为便于阅读的同步投影。存档同时恢复状态和记忆，详见 [独立存档](../SAVES.md)。

## 世界字段

- world_id 稳定，revision 为整数，必需表为 locations/entities/items/actions/quests，可有 title/description。
- location：id/name/description，可选 position_km:[x,y]、background、bgm 和 conditions/text 组成的 descriptions 变体。
- entity：id/kind(player或npc)/name/location/attributes，可选 profile、memory_file、portrait。profile 写人物经历、性格、认知和动机；当前不使用固定 dialogues 台词表。
- item：id/name/owner，可选 description；owner 指实体，首版物品是单件实例。
- action：id/intent/actor/target/duration_minutes/preconditions/effects，可选 name/description/item/ai_interaction。人物接取、交付和赠物设置 ai_interaction:true，target 指对应 NPC。
- quest：id/title/initial_status/complete_when/rewards，可选 giver/description/hidden_until_active。状态为 available（待接取）、active、completed。

## 多人世界

`multiplayer` 为可选对象。缺省按单人世界加载，旧世界和单人存档可直接使用。创作器可通过「多人设置」写入草案。

| 字段 | 缺省 | 含义 |
| --- | --- | --- |
| `enabled` | `false` | 为 `true` 时允许房主加载世界。 |
| `min_players` | `2` | 开始游戏所需人数，房主占一席。多人开局至少需要两人。 |
| `max_players` | `4` | 房间席位上限，校验要求 `1 <= min_players <= max_players <= 4`。 |
| `roam_mode` | `party_together` | `party_together` 由房主带队移动，一次结算整队位置。 `free_roam` 中每人可以去不同地点。 |
| `time_sync` | `vote_advance` | `vote_advance` 由全员手动准备。 `action_budget` 还会按时段分配每个人的行动分钟数，用完后进入准备状态。 |

多人世界继续声明一个 `kind: player` 模板。每席继承基础属性和出发点。动作及任务奖励中的玩家引用绑定本轮行动者，世界级道路和 NPC 时间表中的模板引用绑定房主。物品保持单件实例，模板起始物品归房主。每人有自己的背包、角色状态、私聊与 NPC 信任。共享任务只结算一次，个人奖励归完成者。

多人模式用同一个公共时段时钟。在同一时段中，各人行动按提交顺序结算，NPC 按公共时间判定位置。房主收到当前时段的全员准备后推进一次，并运行已有的期限检查、约见和过夜结算。断线席位保留到重连。模型请求由房主的工作线程处理，回包依照当前房间版本重新校验。私聊默认只随参与者的视图下发，发起方可将本轮对话分享给当前同场队员。

`talestate.multiplayer.Host` 和 `Client` 提供本机及局域网 TCP 原型。房主先 `await host.listen()`，默认绑定本机。局域网使用时传入本机的局域网地址。房主以 `host.owner_token` 登录，队友首次加入使用 `host.join_code`，重连使用客户端收到的 `token`。客户端可发送 `start`、`action`、`text`、`ready` 等请求。准备消息需带当前 `phase`。同一席位在同一房主进程内重发相同请求 ID 会得到原结果。

`save_multiplayer` 和 `open_multiplayer` 在独立目录保存和打开 `talestate.multiplayer/v1`，以世界 ID、版本和内容哈希核对快照。房主进程内的连接凭据与请求缓存单独管理，重启开房后由房主为原席位分发新的重连凭据。单人存档列表与导入导出仍使用原格式。

## 规则

前置条件支持 at(entity,location)、owned_by(item,entity)、quest_status(quest,value)、attribute(entity,attribute,compare,value)、day(value) 和 evidence(match)。evidence 匹配本局已提交的事件。属性比较支持 eq/gte/lte，day 表示当前天数 >= value。

动作效果：move(entity,location)、transfer(item,from,to)、add_attribute(entity,attribute,amount)、activate_quest(quest)。activate_quest 只允许 available → active。任务 rewards 支持属性变化和激活后续邀请，完成时只执行一次。

`complete_when` 接收单个匹配对象或一组任选其一的匹配对象。必需配对为 delivered/item/from/to、combat_won/enemy、spell_learned/spell、clue_found/clue、appointment_attended/visit、npc_decided/npc/decision。匹配对象也可以限定 action 等实际事件字段。任务奖励随首次匹配一起提交。

任务可通过 `deadline_minutes` 设置接取后经过多少游戏分钟算到期，初始已接任务从开局计算。`early_minutes` 是小于期限的提前完成窗口，`quality_when` 可按与 `complete_when` 相同的格式匹配已经记录的优质完成证据。任务经过期限后仍可完成。运行时在委托人处记录一次逾期反馈，在实际见证完成的 NPC 处记录完成反馈，并保存到该 NPC 的 `quest_trust` 属性，创作者可用现有属性条件为后续行动设置门槛。NPC 可配置 `quest_reaction` 为 `strict`、`balanced` 或 `patient`，缺省用 `balanced`。动态日间委托同样可以定义期限与提前窗口。

日间动态委托可用 `motive` 交代缘由，`closing` 仅在证据确认完成后展示。`kind: use` 委托包含已有地点、一次性物品与用途。指定地点实际使用后记录事件，回报委托人才完成。转卖受托物品需要双方在场且同意金币交易。所有完成路径用到的道具均已被另行处置时，任务进入 `failed`。委托人只在玩家主动说明后获得这件任务失败的信息。

玩家属性 `honor` 默认 0，结算范围为 -100 到 100。完成动态委托或兑现交付加 1，擅自转卖或消耗受托物品减 3。引擎根据实际事件结算，并随存档保留。世界可以用既有的属性前置条件读取 `honor`，NPC 的个人信任仍根据自己的见闻结算。

每位 NPC 单独在存档记住玩家给自己留下的印象。本人亲历的任务反馈，以及引用了玩家本轮原话的主观对话判断，可以改变印象。好感和信任用于后台判断，玩家通过角色的语气、反应和行动体会关系变化。

`night_opportunities` 可以设置 `scheduled: true`，由引擎在跳到对应时段且满足前置条件时安排。时段用 `period: morning`（默认）或 `afternoon`，`minutes` 为约见开放时长。其他候选约见由模型选择，也可以跳过。可用 `clock.afternoon_minute` 改午后起点。角色个人计划若带 `due_period: afternoon`，跳到午后时可结算。

NPC 可在实体定义或对应的 `npcs/<id>.json` 中声明 `schedule`。每条规则包含 `start_minute`、`end_minute` 和 `location_id`。分钟数以当天零点为基准，区间含起点，终点归下个时段。跨午夜的安排拆成两条。可用 `location_id: null` 表示离场或途中。无匹配规则时沿用默认位置。已确认的约见及已有的失约行程优先于日程。

较高的 `priority` 先匹配，同级时先匹配带生效 `condition` 的规则，再按声明顺序取第一条。条件使用引擎的规则语法，日程里的 `at` 读取已记录的基础位置，避免人物的日程互相循环引用。可用 `available: false` 保留人物在场，同时暂停交谈和交易，并通过 `unavailable_reason` 说明。非接触式替代行动可独立声明，例如在入口留言。带期限的已接委托逾期后仍按正常交付证据结算。

带日程的世界启用分类耗时，也可以单独用 `clock.action_costs` 启用。类别为 `observe`、`talk`、`inquire`、`search` 和 `rest`。每类可配置整数 `min`、`default` 和 `max`。自由输入的模型建议经过范围限制，作者声明的 `duration_minutes` 用于已有动作。前端直接读取动作的 `estimated_minutes`、`arrival_label` 和 `locked_reason`。

NPC 可声明 `trusted_topics`。每个话题包括 `id`、`title`、`information`、`minimum_trust` 和可选 `preconditions`。在场、尚未分享且 NPC 的隐式信任达到条件时，玩家可在对话中询问。线索经 `trusted_information_shared` 事件写入，并可被作者通过 `evidence` 按 `npc` 和 `topic` 引用。

调查效果使用 `{op:investigate, entity, location, clue}`，玩家须在指定地点，产生 clue_found。人物决定使用 `{op:npc_decision, npc, decision}`。动作必须将该人物设为 target 并启用 ai_interaction。运行时只在该人物明确返回 decision_outcome=accept 后提交决定。

签发证明、介绍信等任务凭证时，先在 `items` 定义名称和内容，设置 `owner: null`、`category: quest`。签发动作以签发人为目标，启用 `ai_interaction`，含 `{op: item_unissued, item}` 前置条件以及同一 NPC 的 `npc_decision` 和 `{op: issue_item, item, npc}` 效果。NPC 确认同意后，运行时一次记录制作与交付事件，物品归入玩家背包。正式交验使用 `owned_by` 和指定接收人的 `transfer`，后续行动可匹配该动作产生的 `delivered` 证据。凭证通过这些动作流转。

`night_opportunities` 的每项需要 id、npc、location、title、minutes，可加 preconditions。角色须有足够时间到达，并从新时段起停留 minutes 分钟。玩家须在时限内到场并选择赴约，才留下 appointment_attended。

约见可填写 `on_missed`，包含另一个已存在的 `location`、到达后的停留时间 `minutes` 和在场时显示的 `activity`。实际失约且道路开放时，NPC 按路网出行，办完事再返回原地点。路途中两地都无法找到其本人。计划变化与失约事件一起保存，其他 NPC 不会自动知道改计划的原因。没有后续行程或道路未开放时，沿用原有返程逻辑。

夜间角色可请求转交已有物品，也可写信。提案使用 `request:{recipient,title,letter:{name,text},return_receipt}`。运行时保存信件 ID、作者、收件人、来源事件和实际归属，并创建委托。如果需要回执，首段交付后再发出可选的回执委托。信件、回执、委托和约见进本局存档。

## 自由输入的约束

玩家可以按自己的措辞说话和描述行动。世界包声明规则、权限和推进条件，引擎根据当前状态判断行动结果。界面只需要提供输入入口，模型可以提出结构化的行动意图。

| 边界 | 判定规则 |
| --- | --- |
| 玩家意图 | 询价、设想、闲聊和询问进度可以得到回应。购买、交付、接任务等状态变化须有明确意图。意思不清楚时先追问，复合行动按实际发生的顺序逐步结算。 |
| 地点与权限 | 按当前地点、道路是否开放、出行方式、物品归属、余额、职业和授权判断。到达地点与取得场内权限分别校验。 |
| 证据与人物认知 | 世界事件、玩家已知信息与各 NPC 的所知分别记录。人物只能依据亲历、已收到的转述或已获准分享的资料回应。玩家声称完成某事时，先保存为自述。 |
| 剧情与关系 | 序章和主线转折由世界包声明的触发条件推进。玩家可以闲聊、观察或暂缓跟进。接委托、订立承诺和选择关系路线需要玩家明确表达，涉及 NPC 决定时还要有该人物的有效回应。 |
| 候选内容 | 模型提议的新线索、委托或临时事件须有现存来源，并符合可用行动类型与世界边界。校验通过并写入事件后才能影响后续玩法。 |
| 结算与叙述 | 判定拒绝时保留原有世界状态，反馈当前阻碍。规则允许但实际失败的行动可以产生明确代价，由世界包定义。带危险标记的行动先明确风险，再等待玩家确认。叙述以已提交事件为依据。 |

回放验收以状态和事件为准。询问价格后余额保持原值，未经许可的调阅保留档案原状态，口头称已送达不会改变物品归属。符合规则的交付只完成一次，重试和读档后不会重复领奖。未取得分享权限时，NPC 的模型输入也应排除对应秘密。

当前 `constraints.py` 提供通用前置条件与模型提案校验。执行与事件提交由引擎负责，人物知情范围由各角色的上下文负责。生成模块输出世界包数据，规则模块可用手写世界包和生成世界包分别回放验证。

## 地图与时间

可选 map：size_km:{width,height}、walking_speed_kmh、routes:[{from,to,distance_km}]。道路双向且连通，运行时生成 travel.<destination> 相邻行动；路程除以速度，向上取整为分钟。地点 position_km 与地图尺寸供未来地图显示使用，实际耗时按道路，不按图片像素。

可选 clock 包含 start_minute、night_minute、home 和 conversation_minutes。海岸示例为 480/1200/home/5，即 08:00 开始、20:00 入夜。家中睡觉由运行时完成跨日。模型配置用于可选的夜间摘要和互动，快进或模型失败时仍可按本地规则进入次日。详见 [地图与时间](../DAY-CYCLE.md)。

## NPC 记忆与 AI

memory_file 指向 npcs/<id>.json，包含 npc_id/profile/initial_memories:[{id,text}]。初始认知是人物历史，不是当前状态；本局亲历与交谈按人物写文件并关联 event_id。完整记录保留在磁盘，模型上下文读取该人物最近信息和简单关键词召回。

自然语言首先解释为合法 action_id 或在场 npc_id。角色交互再将背景、记忆、当前时刻和拟提交结果交给模型。未配置模型或模型服务暂时不可用时，运行时可以识别已有行动名称与明确的普通赠物指令，并根据实际事件生成本地反馈。模型格式错误和越权操作保留拒绝原因。物品、奖励与任务完成条件由引擎结算。

当前样例的委托与邀请：村庄阿黛拉交出药包并激活送药任务；玩家交给奥多后奖励一次并激活次日邀请；day>=2 时奥多可以实际转移旧罗盘给玩家。此后不增加预设新剧情。

## 媒体与创作工具

media/manifest.json 分 backgrounds、portraits、bgm、sfx、voice，路径相对于该世界目录。人物按 NPC 与表情 ID 引用，音频图片不塞进 world.json。允许占位图；替换同 ID 文件无需改玩法 hash。

tools/world_builder 提供 generate/edit/compile/validate/export，复用 runtime/talestate/content.py 的 validate_world(definition) -> list[dict]；compile/validate/export 不依赖模型。生成数量不由样例限制。世界内容生成后必须使用同一运行时可执行的规则，不能只靠叙述宣称行为已经实现。
