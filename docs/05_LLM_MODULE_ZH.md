# LLM 模块：偏好理解与推荐解释（分支 feature/llm）

按 `docs/04_PLANNING_AND_LLM_HANDOFF_ZH.md` 约定的接口实现。

| 文件 | 内容 |
|---|---|
| `app/llm.py` | `POST /llm/preferences`、`POST /llm/explanations`、OpenAI 调用、校验、用量日志 |
| `tests/test_llm.py` | 47 项测试；包括组员给的 JSON 格式，以及由 `app/planner.build_plan` 实际生成的输入 |
| `scripts/llm_live_demo.py` | 真实调用 LLM；默认只需要 LLM key，加 `--with-plan` 才连 PredictHQ 和规则排程 |
| `scripts/llm_usage_report.py` | 按模型、任务汇总 token 用量和估算费用 |

## 职责边界

| 部分 | 负责 |
|---|---|
| LLM | 理解偏好；为已校验的日程写推荐理由和取舍说明 |
| `app/planner.py`（规则模块） | 时间冲突、可用时段、预算、转场缓冲；生成 `llm_context` |
| 后端（`app/llm.py`） | 复查日程、校验模型返回的格式和 event_id、处理调用失败、记录 token |

## 四条规则如何在代码中保证

1. **偏好接口不改写 constraints。** 模型的 JSON schema 中没有日期、可用时间、预算字段，模型多返回字段会被拒绝并重试。响应里的 `constraints` 直接复制请求里的值，不经过模型。文字和表单冲突或条件含糊时，返回 `clarification_questions`。后端另外检查一种情况：偏好时段完全落在可用时间之外时，追加一个 `source: "backend_rule"` 的问题。
2. **排程由 Python 完成。** `/llm/explanations` 只解释规则模块生成的日程。调用模型前，后端一定会检查：日程不为空，`time_constraints_passed` 为 true，`event_ids` 不重复，`eligible_events` 正好是选中活动的来源记录。如果传入了 `constraints`，每个活动都必须在请求的日期、并落在 `available_start`–`available_end` 之内。如果传入了 `/plan` 的 `items`，还会逐项复查：计划开始时间和来源一致，结束时间要么和来源一致、要么明确标为估计，相邻活动满足转场缓冲；没有 `items` 时，按来源时间检查活动之间是否重叠。任何一项不通过都返回 422，不调用模型；LLM 不修复日程。
3. **event_id 必须属于输入日程。** 选中的 ID 作为 JSON schema 的 enum 传给模型，后端再检查一次：出现日程以外的 ID（包括真实存在、但没被选中的活动）、漏解释或重复解释，都视为无效。
4. **null 表示未知。** 模型只写理由，不输出价格、时间、链接字段。`warnings` 由后端根据数据生成：票价未知、结束时间为估计值、开始时间可能不准、没有原始链接、预算未核实，不依赖模型。模型写的文字会被扫描，以下内容都判为无效：网址；**任何不等于已核实来源票价的金额**（用户预算不是票价的依据，所以预算 $100 时写 "Tickets cost $100" 也会被拒）；只要有活动票价未核实，就不能出现"免费""在预算内""便宜"这类说法，除非是否定句，比如"不代表免费""无法确认是否在预算内"；以及不属于来源开始/结束时间或用户可用时间的钟点。**估计的结束时间不在允许范围内**，所以模型无法把估计值写成事实。

输出无效时，会把错误原因反馈给模型重试 1 次；两次都失败返回 502，已校验的日程本身不受影响。

## POST /llm/preferences

请求（`constraints` 和 `/plan` 的格式相同）：
```json
{"user_text": "晚上想听爵士，安排轻松一点",
 "constraints": {"city": "New York", "date": "2026-12-12", "timezone": "America/New_York",
                 "available_start": "17:00", "available_end": "23:30",
                 "ticket_budget_usd": null, "strict_budget": false}}
```

响应（以下为 **LLM_MODE=fixture 测试数据，不是真实模型输出**）：
```json
{"constraints": {"city": "New York", "date": "2026-12-12", "timezone": "America/New_York",
                 "available_start": "17:00", "available_end": "23:30", "ticket_budget_usd": null, "strict_budget": false},
 "preferences": {"preferred_categories": ["concerts"], "keywords": ["jazz"],
                 "preferred_time_period": "evening", "pace": "relaxed"},
 "max_events": null,
 "defaults_applied": [],
 "clarification_questions": [],
 "requires_confirmation": true,
 "llm": {"source": "fixture", "model": "fixture-no-llm", "attempts": 1,
         "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
         "notice": "Test data from LLM_MODE=fixture. Not a real model call; do not use in evaluation."}}
```
- `preferences` 可以直接作为 `POST /plan` 的 `preferences`；`max_events` 不为 null 时传给 `/plan` 的 `max_events`。
- 文字中看不出类别或节奏时，使用 planner 的默认值，并在 `defaults_applied` 中注明。
- `keywords` 必须是**英文**搜索词（活动数据是英文的，规则排程按子串匹配标题和描述）：模型返回非英文关键词会被判为无效并重试一次；"show""evening""concert" 这类泛泛的词会被去掉，去掉的词列在 `dropped_keywords` 里。
- 时段和节奏只在原话明确说到时才填写，不从可用时间推断；"一场""一个"这类说法会解析成 `max_events`。
- 后端另有两条确定性规则（不依赖模型是否听从提示词），改动都写在 `backend_adjustments` 里：
  - 原话里没有数量表达（如"一场""最多两个""just one""up to 3"），就清空模型给的 `max_events`；
  - 模型把所有类别都列出来，视为"没有类别偏好"，改用 planner 的默认类别，并在 `defaults_applied` 注明。
- `GET /llm/version` 的 `postprocess_version` 是这些后端规则的版本号，提示词没变但规则变了时也能区分。
- `clarification_questions` 和 `requires_confirmation` 是两回事：前者是需要用户回答的问题（可以为空）；后者**始终为 true**，表示模型解析出的偏好要先显示给用户，用户确认（或修改）后才能用于 `POST /plan`，即使没有任何问题也一样。
- `clarification_questions[]` 包含 `topic`（date / available_time / budget / category / time_period / pace / other）、`question`、`reason`、`source`。前端显示这些问题，**由用户自己修改表单**后再调用 `/plan`。

## POST /llm/explanations

请求支持两种写法：

- **完整格式**：`/plan` 响应中的 `llm_context` 原样传入（推荐，后端会做完整复查）。静态示例：`contracts/llm_explanation_request.example.json`。
- **简化格式**（组员给的 JSON）：`constraints` 可以省略；`validated_itinerary` 可以只有 `event_ids`、`time_constraints_passed`、`budget_verified`。

两种写法都可以额外加上可选的 `user_text`（只用于让语气贴近用户原话）。

响应（字段和 `contracts/llm_explanation_response.example.json` 一致，另加 `data_mode` 和 `llm`）：
```json
{"data_mode": "live_provider",
 "summary": "...",
 "event_explanations": [{"event_id": "...", "reason": "..."}],
 "tradeoffs": ["..."],
 "warnings": ["「...」票价未知，不代表免费。", "「...」的结束时间是估计值，并非来源确认。", "预算是否满足无法确认。", "..."],
 "llm": {"source": "openai", "model": "...", "attempts": 1, "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}}}
```
时间、地点、价格、链接请用 `/plan` 的 `validated_itinerary` 显示，不要从解释文字里解析。`/plan` 返回 `status: empty` 时不要调用本接口（调用会返回 422）。

**解释的事实表述限制**（提示词 `23290bed539d715e` 起，之前是 `5481fe0c7886375f`；`0692497bed39e537` 起加了节奏一致性）：
- 关键词匹配状态由后端按排程器的规则重新计算（标题加描述的子串匹配），不采用前端传来的值，也不由模型判断；每个活动以 `keyword_match`（`matched` / `unmatched` / `not_requested`）传给模型。
- 后端对模型回复做确定性的模式检查（`claim_problems`），不通过就带着错误说明让模型重写一次，两次都不通过返回 502，不显示有问题的文字：
  - 交通或路线说法（如 "travel is manageable"、"venues are close"）必须同一句写明"实际交通时间未核实"，否则拒绝；
  - "only N events fit"、"no other events"、"best/optimal plan"、"searched all events" 这类说法拒绝，除非明确否定（如 "this does not mean only three events fit"）；
  - 把这份日程描述成和 `preferences.pace` 不同的节奏（如 pace 是 balanced 却写 "a relaxed pace"、"a busy schedule"、"the pace is relaxed"、"节奏轻松"）拒绝；否定（"not a busy schedule"）、比较（"less packed than…"、"a more relaxed pace than…"）、建议（"choose a relaxed pace if…"）和普通形容词（"relaxing jazz"、"a calm venue"）不算；
  - `unmatched` 的活动：理由必须说明它是所选类别内的替代选择、不匹配关键词，不能声称匹配关键词或"完美符合"；有 `unmatched` 活动时，不能说"所有活动都符合兴趣"。
- 这些是**规则匹配，不是完整的语义验证**：换一种说法表达同样的错误意思可能检查不出来；没有关键词的"为什么没匹配"之类的编造只靠提示词约束。
- 用户可见的解释仍为英文（`output_language: "en"`）。

## 错误格式

`/llm/*` 的所有错误都按组员约定的格式返回（`/events`、`/plan` 仍是原来的 `{"detail": ...}`，不受影响）：

```json
{"error": {"code": "LLM_UNAVAILABLE", "message": "The language model service is temporarily unavailable.", "retryable": true}}
```

| code | HTTP | retryable | 含义 |
|---|---|---|---|
| INVALID_REQUEST | 422 | false | 请求字段缺失或不合法 |
| EMPTY_ITINERARY | 422 | false | 日程为空，应该显示排除原因，不调用 LLM |
| INVALID_ITINERARY | 422 | false | 日程没通过复查（ID、时间、缓冲等） |
| LLM_NOT_CONFIGURED | 503 | false | 后端没有配置 key 或模型名 |
| LLM_AUTH_FAILED | 503 | false | key 被拒绝 |
| LLM_MODEL_UNAVAILABLE | 503 | false | 配置的模型不可用 |
| LLM_RATE_LIMITED | 429 | true | 限流或额度不足 |
| LLM_TIMEOUT | 504 | true | 请求超时 |
| LLM_UNAVAILABLE | 502 | true | 连不上模型服务，或服务返回异常 |
| LLM_INVALID_OUTPUT | 502 | true | 模型输出两次都没通过校验；日程本身不受影响 |

## token 用量

每次模型请求（包括重试）都会在 `logs/llm_usage.jsonl` 追加一行：时间、task、模型、是否成功、input/output/total tokens、耗时。只记录数量，不记录用户输入。`logs/` 已加入 .gitignore。每个响应的 `llm.usage` 是该次接口调用的合计。

```sh
python scripts/llm_usage_report.py
python scripts/llm_usage_report.py --input-price 0.40 --output-price 1.60   # 每百万 token 的美元价格，以官网当前价格为准
```

## 没有 key 时开发

在 `.env` 设置 `LLM_MODE=fixture`。两个接口会返回确定性的测试数据，`llm.source` 为 `"fixture"`，并带 `notice` 说明这不是真实调用。**报告和实验结果不能使用 fixture 数据。**

## 真实调用验证

前提：`.env` 中有可用额度的 `OPENAI_API_KEY`、`OPENAI_MODEL`；`LLM_MODE` 留空（设为 fixture 时脚本会直接拒绝运行）。完整链路还需要 `PREDICTHQ_API_TOKEN`。

```sh
# 1. 只测 LLM：真实调用 /llm/preferences 和 /llm/explanations（解释用组员的虚构示例日程）
python scripts/llm_live_demo.py --summary docs/llm_verification.json
# 2. 完整链路：/llm/preferences → /plan（PredictHQ 真实活动）→ /llm/explanations
python scripts/llm_live_demo.py --with-plan --date 2026-12-12 --summary docs/llm_verification.json
```

每一步都会记录：HTTP 状态、是否成功、耗时、模型、提示词版本（`GET /llm/version` 返回的哈希）、重试次数、输入/输出 token。另外自动检查：constraints 没被改、`requires_confirmation` 为 true、两次都是真实模型（不是 fixture）、解释只引用日程里的 ID、有后端生成的提醒。

- **完整记录**（模型原文、真实活动标题）保存在 `evaluation/private/`，已被 git 忽略，不上传。
- **脱敏摘要** `docs/llm_verification.json` 可以上传：只包含 commit、模型、提示词版本、参数、各步骤状态/耗时/token、排程的数量与状态、检查结果；不包含密钥、模型原文、真实活动标题或 ID。
- token 明细另见 `logs/llm_usage.jsonl`（已忽略），汇总用 `python scripts/llm_usage_report.py`。

`GET /llm/version` 也可以直接查看当前的模型、参数和提示词版本。
