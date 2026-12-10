# 实验流程：规则基线 vs 完整系统（分支 feature/experiments）

本分支提供实验框架：**20 个场景、固定活动数据（快照）、实验脚本和结果导出**。正式实验要等 `feature/llm` 合并后再运行。框架用虚构数据和 fixture LLM 干跑通过，干跑结果都标记为 DRYRUN，**不能写进报告**。

| 文件 | 作用 |
|---|---|
| `experiments/scenarios.json` | 20 个场景：输入、标准答案、预期行为 |
| `experiments/fixtures/*.json` | 7 份虚构活动数据，每个边界场景单独一个日期，互不干扰 |
| `scripts/capture_snapshot.py` | 抓取一天的真实 PredictHQ 活动，保存成快照（需要 PredictHQ token） |
| `app/snapshot.py` | 设置 `EVENT_SNAPSHOT_PATHS` 后，`/events` 和 `/plan` 只读快照，不再请求 PredictHQ |
| `scripts/run_experiment.py` | 跑 A/B 两组，导出逐次日志和汇总表 |
| `experiments/evaluate.py` | 独立校验器和评分函数（不依赖排程器自己给的标记） |
| `compose.experiment.yaml` | 让 Docker 中的 API 读取同一份快照 |
| `tests/test_experiment.py` | 20 项测试 |

## 1. 联调验收（正式实验前）

| 检查项 | 怎么验证 | 状态 |
|---|---|---|
| 自然语言 → 解析 → 确认 → `/plan` → 解释 → 排除后重排 | 实验脚本 B 组完整执行这条链路；R1–R3、M4 包含修改后重排 | 框架已跑通；需在真实 key 和快照上再跑一次 |
| 解析后要求确认，不覆盖日期、时间、预算 | `requires_confirmation` 恒为 true；每次记录 `constraints_unchanged` | 每次运行自动检查 |
| 模糊问题 | P4 预期模型提问（budget / category）；脚本模拟用户只回答模型实际问到的问题 | 自动评分 |
| 模型调用失败 | `tests/test_llm.py` 覆盖 401/404/429/5xx/超时/输出无效；实验中的错误写入 `errors` 列 | 单元测试已覆盖 |
| 无活动 | R4、M2 预期 `status=empty`，并且不调用解释接口 | 自动检查 |
| 缺失价格 | M1：有日程时预算状态必须是 unknown；解释由后端追加"票价未知"提醒 | 自动检查 |

网页（Streamlit）上的确认流程需要前端接入 `/llm/preferences` 后人工走一遍，并截图留证。

## 2. 固定实验版本

每次运行都会自动写 `manifest.json`，内容包括：git commit 和分支（以及工作区是否有未提交修改）、模型名、提示词版本（`/llm/version` 返回的哈希）、模型参数、`planner.py`/`llm.py` 等文件的 sha256、场景文件版本和哈希、所用快照的 sha256。

规则：**正式实验必须在已提交的代码上运行**（manifest 里 `dirty` 应为 false）。实验期间如果修改了代码或提示词，提示词哈希或 commit 会变化，受影响的场景要重新运行，并在报告里写清楚用的是哪个版本。

## 3. 保存同一份活动数据

由有 PredictHQ token 的组员运行：

```sh
python scripts/capture_snapshot.py --date 2026-12-12
```

- 抓取当天全部 7 个类别、全天、半径 30 km 的活动（最多 10 页 × 50 条）。
- 完整快照存到 `evaluation/private/snapshots/`（git 忽略，不上传公共仓库）。查询条件、抓取时间、数量和 sha256 存到 `experiments/snapshot_manifests/`，**这个要提交**。
- 快照日期要选**至少两天之后**：`/plan` 会拒绝过去的日期，也会排除已经开始的活动，所以必须在活动日期之前跑完全部实验。
- 文件里不包含 token、请求头或原始接口返回。
- 要把快照文件**私下**发给负责跑实验的人，A、B 两组都用这同一个文件。

真实快照和虚构数据分开保存：`meta.data_mode` 分别是 `live_snapshot` 和 `synthetic_fixture`，两者不能覆盖同一天，结果也按 `data_source` 分开统计。

## 4. 比较组

| 组别 | 做什么 |
|---|---|
| **A：规则基线** | 把 `group_a`（等于标准答案的结构化条件）直接传给 `/plan`，不调用 LLM |
| **B：完整系统** | `/llm/preferences` 解析 `user_text` → 脚本模拟用户确认 → `/plan`（同一套规则、同一份数据）→ `/llm/explanations` |

- 模拟确认：B 组按解析结果确认；只有当模型确实问到某个问题时，才采用场景里预先写好的回答（`confirm_overrides`）。模型没问到的错误会原样进入排程，这样才能如实反映解析错误对结果的影响。
- B 组的 `max_events`：模型解析出数量就用解析结果，否则用默认值 3。A 组直接填写明确的数量。
- 自然语言解析的正确性单独评分（`parse_scores.csv`），和排程结果分开报告。
- **两组日程相同是正常的。** `comparison.csv` 有 `same_itinerary` 列；LLM 的作用是理解偏好和解释，不能把相同的日程说成排程能力提升。

## 5. 20 个场景

每类 4 个。真实数据 13 个，虚构数据 7 个（每个场景单独一个日期，比如 2030-01-10，用来覆盖真实快照很难碰到的边界情况）。标准答案的顺序是：类别 / 关键词 / 时段 / 节奏 / 数量。类别为 `[]`、节奏为 None 表示"没提到，应使用默认值"。

| ID | 类型 | 数据 | 可用时间 | B 组输入 | 标准答案 | 预期行为 |
|---|---|---|---|---|---|---|
| N1 | 普通规划 | 真实 | 09:00–23:00 | 明天全天都有空，在纽约随便帮我安排几个活动。 | [] / [] / None / None / None | 依赖真实数据；只检查通用不变量 |
| N2 | 普通规划 | 真实 | 12:00–18:00 | 下午想去看场演出，比如话剧或者音乐剧。 | ['performing-arts'] / [] / afternoon / None / None | 依赖真实数据；只检查通用不变量 |
| N3 | 普通规划 | 真实 | 18:00–23:00 | I want to go to a concert in the evening. | ['concerts'] / [] / evening / None / None | 依赖真实数据；只检查通用不变量 |
| N4 | 普通规划 | 真实 | 19:00–21:30 | 只有两个多小时，看一场体育比赛就行。 | ['sports'] / [] / None / None / 1 | 活动数 0–1 |
| P1 | 偏好理解 | 真实 | 17:00–23:30 | 晚上想听爵士。 | ['concerts'] / ['jazz'] / evening / None / None | 依赖真实数据；只检查通用不变量 |
| P2 | 偏好理解 | 真实 | 12:00–23:00 | 想去现场看一场篮球比赛。 | ['sports'] / ['basketball'] / None / None / 1 | 活动数 0–1 |
| P3 | 偏好理解 | 真实 | 10:00–22:00 | I don't want a rushed day. Music or theatre is fine, keep it relaxed. | ['concerts', 'performing-arts'] / [] / None / relaxed / None | 活动数 0–2 |
| P4 | 偏好理解 | 真实 | 13:00–22:00 | 想体验点有文化氛围的东西，别太贵。 | 不评分 / [] / None / None / None / 应提问 | 依赖真实数据；只检查通用不变量 |
| T1 | 时间约束 | 虚构 | 18:00–23:00 | 晚上想听爵士。 | ['concerts'] / ['jazz'] / evening / None / None | status=ok；活动数 1–1；time_or_buffer_conflict |
| T2 | 时间约束 | 虚构 | 17:00–23:00 | 晚上去听音乐会。 | ['concerts'] / [] / evening / None / None | status=ok；活动数 1–1；time_or_buffer_conflict |
| T3 | 时间约束 | 虚构 | 18:00–22:00 | 晚上十点前要回酒店，中间想听音乐会。 | ['concerts'] / [] / evening / None / None | status=ok；选中 fx-t3-a；fx-t3-b 被拒:outside_available_hours |
| T4 | 时间约束 | 虚构 | 12:00–23:00 | 下午到晚上听音乐会，最多安排两个活动。 | ['concerts'] / [] / None / None / 2 | status=ok；活动数 2–2；pace_or_event_limit |
| M1 | 缺失信息与预算 | 真实 | 18:00–23:00 预算50 | 晚上想看话剧，票价最好在 50 美元以内。 | ['performing-arts'] / [] / evening / None / None | 有日程时预算=unknown |
| M2 | 缺失信息与预算 | 真实 | 18:00–23:00 预算30 严格 | 晚上听音乐会，票价必须控制在 30 美元以内。 | ['concerts'] / [] / evening / None / None | status=empty；price_not_verified；预算=no_feasible |
| M3 | 缺失信息与预算 | 虚构 | 00:00–23:59 | 想看一场戏剧表演。 | ['performing-arts'] / [] / None / None / None | status=ok；选中 fx-m3-b；fx-m3-a 被拒:uncertain_start_time |
| M4 | 缺失信息与预算 | 虚构 | 18:00–23:30 | 晚上听音乐会。 | ['concerts'] / [] / evening / None / None | status=ok；选中 fx-m4-b；fx-m4-a 被拒:missing_end_time；修改：change_plan_options |
| R1 | 修改与空结果 | 真实 | 17:00–23:00 | 晚上想看演出或者听音乐会。 | ['concerts', 'performing-arts'] / [] / evening / None / None | 修改：exclude_first_selected |
| R2 | 修改与空结果 | 真实 | 18:00–23:00 | 晚上有空，随便安排点活动。 | [] / [] / evening / None / None | 修改：change_constraints |
| R3 | 修改与空结果 | 真实 | 12:00–23:00 | 想听音乐会。 | ['concerts'] / [] / None / None / None | 修改：change_interest |
| R4 | 修改与空结果 | 虚构 | 10:00–12:00 | 上午十点到十二点有空，想参加个社区活动或者听音乐。 | ['community', 'concerts'] / [] / morning / None / None | status=empty；预算=no_feasible；不调用解释 |

所有运行都会额外检查这些通用不变量：活动 ID 来自本次输入数据、在可用时间内、没有冲突、满足缓冲、不超过数量上限、开始时间和来源一致、缺失的结束时间已标为估计、没有选中被排除的活动、没有安排开始时间不可靠的活动。

真实场景统一使用 `allow_estimated_durations=true`（120 分钟，带标注），否则大量缺结束时间的 PredictHQ 活动都会被排除。虚构场景默认不允许估计，M4 用修改步骤专门测试这一项。

## 6. 运行方式

**在本机直接运行**（不需要启动服务器）：

```sh
python scripts/run_experiment.py --snapshot evaluation/private/snapshots/live_2026-12-12_xxxx.json
python scripts/run_experiment.py --synthetic-only                      # 只跑 7 个虚构场景
python scripts/run_experiment.py --synthetic-only --llm-mode fixture   # 干跑框架，不花钱，结果不可用于报告
python scripts/run_experiment.py --snapshot ... --scenarios P1,P4 --repeat 3   # 代表性场景重复运行
```

**对 Docker 中的 API 运行**（正式实验推荐）：

```sh
EVENT_SNAPSHOT_FILE=live_2026-12-12_xxxx.json docker compose -f compose.yaml -f compose.experiment.yaml up --build
# 另开一个终端：
curl http://localhost:8000/experiment/status      # 确认 event_source=snapshot_replay，sha256 和本地文件一致
python scripts/run_experiment.py --snapshot evaluation/private/snapshots/live_2026-12-12_xxxx.json --base-url http://localhost:8000
```

Docker 验证用 `scripts/docker_verify.py`：`--mode live` 检查普通模式下各个接口和网页（会产生两次很小的 LLM 调用），`--mode compare` 在实验模式下只重跑 A 组（不调用 LLM、不花钱），并和正式实验逐案例对比日程是否完全一致。结果写入可公开的 `evaluation/docker_verification.json`。

脚本会核对 API 正在读取的快照 sha256 和本地文件是否一致，不一致就直接停止，不会出现两组用了不同数据的情况。Docker 运行前要先验证：容器能构建和启动，`/health`、`/events`、`/plan`、`/llm/preferences`、`/llm/explanations` 都能正常返回，并把命令和输出保存下来。

## 7. 每次保存的指标

| 指标 | 来源 |
|---|---|
| 偏好解析正确性 | `parse_scores.csv`：逐字段对比标准答案，记录错误字段 |
| 时间约束 | `time_constraints_ok`、`violations`：独立校验器重新计算，不使用排程器自己的标记 |
| 活动真实性 | `ids_from_input_ok`（排程 ID）、`explanation_ids_ok`（解释 ID） |
| 解释事实一致性 | `manual_review.csv`：每条陈述一行，`auto_flags` 是自动预检结果；**组员人工填写 verdict**（supported / unsupported / unclear） |
| 预算状态 | `budget_status`：verified / unknown / no_feasible |
| 性能与费用 | `total_latency_ms`、`llm_latency_ms`、`model`、`input_tokens`、`output_tokens`、`llm_attempts`、`errors` |
| 预期行为 | `expected_checks_passed`、`revise_checks_passed` |

组员人工核对解释属于技术评估，不是招募参与者的用户实验。先让每个场景、每组各跑一次；有时间和预算的话，再用 `--repeat` 重复跑几个代表性场景，并在报告里写明实际运行次数。

## 8. 实验产物

每次运行输出到 `evaluation/private/runs/<run_id>/`：`manifest.json`、`runs.jsonl`（逐次完整记录）、`summary.csv`、`parse_scores.csv`、`comparison.csv`、`manual_review.csv`。

报告需要的结果表可以从这些 CSV 整理。真实活动的标题等原始内容不要上传到公共仓库；提交汇总数字即可。干跑（`_DRYRUN`）的结果一律不使用。

报告只写技术结论，例如"40 次运行中时间约束检查全部通过""人工核对出 N 条无来源陈述"。没有做用户实验，就不能声称用户更满意或操作更快。
