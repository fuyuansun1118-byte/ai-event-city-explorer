# 真实网页测试发现的问题与修复（排程质量）

2026-12-10 在正式网页上测试时发现：要体育却出现演出、"下午运动然后看演出"没有体现、同一节目的两个场次同时入选、场馆名缺失、没有原始链接。修复前的失败案例已用 `scripts/capture_failure_cases.py` 保存在 `evaluation/private/failure_cases/`（含真实活动数据，不公开）。

## 定位结论

| 问题 | 原因 | 处理 |
|---|---|---|
| 要体育却出现演出 | 只选 `sports` 时，检索和排程都只用 sports，不会混入其他类别（已加测试和运行时断言）。出现演出的情况来自解析结果或用户确认的是**多个类别**（如 sports + performing-arts）：类别是"任选"，排程按关键词得分、时段得分、最早结束时间挑选，不保证每类一场；体育活动数量通常少得多 | 不改选择规则；新增 `preference_coverage` 和提示，明确说明哪个类别没选上、为什么 |
| "下午运动，然后演出" | 偏好接口只有一个时段和一个类别列表，无法表达"先 A 后 B" | 暂不扩展。新增提示"类别是任选，不保证每类都有，也不保证顺序"；建议前端删掉这个示例按钮 |
| 同节目重复 | 同一节目的不同场次是不同的活动 ID，原来没有去重 | 每个节目只选一场，其他场次放在 `other_showtimes` 作为备选 |
| 场馆名缺失 | PredictHQ 只在 venue 类型的 entity 里给场馆名；快照中 726 个活动有 453 个没有，但地址和坐标都有 | 保持未知，不让模型补；日程条目新增 `address`、`latitude`、`longitude`，前端可以显示地址 |
| 没有原始链接 | 快照中 726 个活动的 `url` 全部为空，来源本身没有提供 | 保持为空；前端继续用明确标注的搜索入口 |

## 新的行为

- **同节目去重**：优先用 PredictHQ 的节目组 ID（`event-group` entity，新字段 `series_id`）；没有时用"去掉时间的标题 + 场馆或地址"。没有任何地点信息的同名活动**不合并**，不同场馆的同名活动也不合并。
- **兴趣没有满足时的说明**（`preference_coverage` 和 `warnings`）：对每个选中的类别和关键词分别说明：
  - `not_retrieved`：检索到的候选里没有（写明"在这次检索返回的 N 个活动中"，不说全纽约没有）；
  - `not_retrieved_search_truncated`：检索达到页数上限，后面可能还有；
  - `none_fit_constraints`：有匹配的活动，但都不符合约束，附主要原因（如时间段外）；
  - `not_selected`：有可用的，但选了别的。
- **关键词**：原来检索最多 3 页、按开始时间排序，晚一些的活动可能检索不到，关键词就起不了作用。现在如果检索被页数截断，会对每个关键词（最多 3 个）额外按关键词检索一页。
- **不匹配关键词的入选活动会被标出**：关键词只加分，排不满时会用同类别里不匹配关键词的活动填补空位（选择规则不变，以免改变正式实验结果）。现在会在 `preference_coverage.selected_without_keyword_match` 列出这些活动，并提示"N 个入选活动不匹配任何关键词"。
- 类别过滤加了运行时断言：选中的活动一定属于用户确认的类别。

## API 兼容性

请求格式不变。响应只**新增**字段：`preference_coverage`、`source.keyword_pages`、日程条目的 `address` / `latitude` / `longitude` / `other_showtimes`、`unselected_events` 中的 `same_show_other_time` 原因和 `same_show_as`、活动的 `series_id` / `venue_id`。

## 给前端的建议

1. 删掉 "Something sporty in the afternoon, then a show" 示例按钮（系统做不到"先后顺序"）。
2. 显示 `warnings` 里关于类别和关键词的说明，或者按 `preference_coverage` 显示"体育：没有符合时间段的活动"之类的提示。
3. 场馆名为空时显示 `address`，不要写成"未提供"了事；`other_showtimes` 可以显示为"其他场次"。

## 修复前的失败案例（2026-12-11 03:17 UTC，线上 commit `e1bf69a`）

| 案例 | 修复前 | 修复后（用保存的响应重放） |
|---|---|---|
| C1 只要体育，12:00–18:00 | 只检索到 1 场体育且不在时段内，返回空日程，没有说明 | 仍为空（没有可选的体育活动），但会说明原因 |
| C2 "下午运动然后演出"，12:00–23:00 | 3 场都是演出，其中 Rockettes 的 13:00 和 16:00 两场同时入选；有 5 场体育可选但都没选 | Rockettes 只选一场，其余作为备选；提示体育没有被选上，类别是任选，不保证顺序 |
| C3 同上，17:00–23:00 | 3 场都是演出 | 结果相同，加上同样的提示 |
| C4 晚上的篮球赛 | 选中一场篮球赛 | 不变（本来就正常） |
| C5 带跳舞的节日演出，10:00–23:00 | Rockettes 的 10:00、13:00、16:00 三场同时入选 | Rockettes 只选一场（另 3 场作为备选）；空出的位置被一个不匹配关键词的活动填补，现在会明确标出 |

原始数据核对（PredictHQ 一页 50 条）：24 条有场馆信息，2 条有节目组 ID，**没有任何 `url` 字段**，所以场馆名和链接缺失是来源本身的问题。"出现摄影活动"是因为 PredictHQ 把一个摄影活动标成了 performing-arts，属于来源的分类问题。

## 验证

- 新增 12 个回归测试（`tests/test_plan_quality.py`），全部测试 191 个通过。
- 在正式实验的固定快照上重跑 A 组（规则排程，不调用模型）：20 个案例的日程与正式实验**完全相同**，预期检查 26/26 通过。原实验结果不变，不需要重跑付费实验。
- 这次修复没有做推荐质量的对比评估，所以不能说"推荐质量提高了"；只能说修复了重复场次，并对缺失的兴趣给出说明。

## 第二轮（2026-12-10 晚）：逐活动关键词状态 + 解释的事实表述

**1. 逐活动关键词匹配状态（`/plan`）**

字段路径：`validated_itinerary.items[i].keyword_match_status`（`llm_context.validated_itinerary.items[i]` 相同），配合已有的 `validated_itinerary.items[i].matched_keywords`。

| 值 | 含义 |
|---|---|
| `matched` | 用户给了关键词，这个活动命中了 `matched_keywords` 里列出的那些 |
| `unmatched` | 用户给了关键词，这个活动一个也没命中（只是为了填满时间、属于所选类别的替代选择） |
| `not_requested` | 用户没有给关键词，不要显示"未匹配" |

结果来自排程器自己的匹配（标题加描述、不区分大小写的子串），不由模型判断；排程规则不变（关键词仍是软偏好）。

**2. 解释的事实表述（`/llm/explanations`）**

正式网页上出现过 "keeping travel and timing manageable"、"Only three events fit the balanced pace and timing constraints"。这两句都没有依据：只有固定转场缓冲，没有路线或交通时间；`max_events=3` 是数量上限；候选检索可能被分页截断。提示词改为 `23290bed539d715e`（原 `5481fe0c7886375f`），并新增后端检查，见 `docs/05_LLM_MODULE_ZH.md`。

把新检查用于之前保存的解释（只是统计，不改历史结果）：v2 的 21 份解释中有 4 份会被要求重写（其中 1 份就是 "time to move between venues"，3 份是不匹配关键词的活动没有说明是替代选择）；v1 的 21 份中有 19 份，因为 v1 的关键词几乎都无法匹配英文活动文字。

**验证**：新增 14 个离线测试，用预先写好的模型回复调用真实接口（错误说法被拒并重试、两次都错返回 502、允许的说法一次通过、不匹配活动必须说明是替代、没有关键词时不要求、前端传来的匹配结果被忽略），全部 206 个测试通过。历史实验（v1 `5481fe0c…` 解释提示词）保持原样，不重跑。

**真实验收（一次，2026-12-11 03:4x UTC）**：线上 commit `acc5950`，解释提示词 `23290bed539d715e`。从正式网页的来源调用：输入 "Jazz concerts this evening"，17:00–23:00。
- `/plan` 选出 2 场：Harlem Jazz Series（`keyword_match_status: matched`，`matched_keywords: ["jazz"]`）和 Pup Punk（`unmatched`，`[]`）。
- `/llm/explanations` 一次通过（attempts = 1）。不匹配的那场写成 "does not match your keyword 'jazz' … an alternative concert option within your preferred category"；时间说成 "fits within your available hours and respects the planner's 30-minute buffer"；数量说成 "up to three events but only two were selected"；转场的 tradeoff 写明 "real travel time is not accounted for"。没有出现"交通方便""只有 N 场可行""最优"之类的说法。
- **发现一处检查不到的错误**：summary 写了 "a relaxed pace"，但用户的节奏是 balanced。这是语义错误，现有的规则检查覆盖不到，说明这些检查不是完整的语义验证。

## 第三轮：节奏一致性检查（只做离线测试）

验收时 summary 写了 "a relaxed pace"，但 `preferences.pace` 是 balanced。新增确定性检查 `pace_problems`：只看明确描述这份日程节奏的肯定表述（"<词> pace"、"<词>-paced"、"<词> schedule/itinerary/plan"、"pace is <词>"、"节奏轻松" 等），与 `preferences.pace` 不一致就要求重写；否定、比较、建议和普通形容词不算。重试用完仍不通过时返回原有的 `502 LLM_INVALID_OUTPUT`（`retryable: true`，提示日程本身不受影响），前端应保留日程。

提示词加了一条"提到节奏时只能用 preferences.pace"，版本从 `23290bed539d715e` 变为 `0692497bed39e537`。

**验证**：新增 19 个离线测试（6 个错误说法被拒并重试、10 个否定/比较/建议/普通形容词不误判、relaxed 日程可以写 relaxed、重试用完返回原错误且请求中的日程不变、没有节奏时不检查），全部 225 个测试通过；对之前保存的 42 份解释运行这条规则，0 次触发。**本次没有重新做线上验收**；这仍是规则匹配，换一种说法（例如 "an unhurried evening"）可能检查不到，不代表解释在语义上全部正确。
