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

**只测 LLM（默认，不需要 PredictHQ token）**：`.env` 里配置 `OPENAI_API_KEY`、`OPENAI_MODEL`，`LLM_MODE` 留空。

```sh
python scripts/llm_live_demo.py --text "晚上想听爵士，安排轻松一点"
python scripts/llm_live_demo.py --context 某个真实的llm_context.json   # 用组员从网页下载的真实日程
```

偏好理解用你输入的文字，推荐解释默认用组员的虚构示例日程（`data_mode` 为 `synthetic_fixture`）。两次模型调用都是真实的。

**完整链路**（还需要 `PREDICTHQ_API_TOKEN`）：

```sh
python scripts/llm_live_demo.py --with-plan --date 2026-12-12
```

依次调用 `/llm/preferences` → `/plan` → `/llm/explanations`，默认允许对缺失结束时间的活动使用标注过的 120 分钟估计时长，加 `--no-estimates` 可关闭。

两种方式都通过 FastAPI 的实际路由运行。记录保存在 `evaluation/private/`（已在 .gitignore 中），token 用量写入日志。
