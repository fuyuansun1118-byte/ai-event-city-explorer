# 规则排程与 LLM 并行开发交接

## 本轮已实现

- POST /plan 根据真实 PredictHQ 记录生成单日规则日程。
- 检查当地日期、可用时间、已经开始的活动、时间冲突和固定转场缓冲。
- 排除开始时间未知的记录；缺失结束时间默认排除，用户明确允许后才采用标注的估计时长。
- 严格预算要求已核实票价；当前 PredictHQ 接口票价均为未知，严格预算可能返回空结果。
- 支持 excluded_event_ids，修改偏好后可重复 POST /plan 重新规划。
- 生成 llm_context，供组员解释已校验日程。此模块不调用 OpenAI。

## 请求和输入协议

参考 contracts/plan_request.example.json 和 contracts/plan_request.schema.json；例子全是显式标注的虚构测试数据。date 要替换为今天或未来日期。

POST /plan 请求结构：

```json
{
  "constraints": {
    "city": "New York",
    "date": "2030-01-10",
    "timezone": "America/New_York",
    "available_start": "18:00",
    "available_end": "23:00",
    "ticket_budget_usd": 100,
    "strict_budget": false
  },
  "preferences": {
    "preferred_categories": ["concerts"],
    "keywords": ["jazz"],
    "preferred_time_period": "evening",
    "pace": "balanced"
  },
  "excluded_event_ids": [],
  "transfer_buffer_minutes": 30,
  "allow_estimated_durations": false,
  "estimated_duration_minutes": 120,
  "max_events": 3,
  "max_pages": 3,
  "radius_km": 30,
  "output_language": "en"
}
```

- constraints 由用户确认，LLM 不能自动覆盖。
- 时间只支持同一天的 HH:MM，开始必须早于结束；跨午夜不支持。夏令时切换造成的不存在/歧义时刻会拒绝。
- preferred_categories 是明确的检索类别筛选；keywords 和 preferred_time_period 是软排序信号，不是必须满足的硬约束。
- max_pages 最多 5，每页 50 条，最多取 250 条候选；只检索可用时段内开始的活动。不是全城所有活动搜索。
- 请求不接受直接提交活动或票价，候选必须由后端从 PredictHQ 获取。

## 排程规则

透明的贪心启发式：关键词命中优先，再按较早结束、开始、ID 排序；逐个检查是否能插入日程和是否超过活动数量或已知票价限制；最后按时间显示。不是全局最优解，也不是 AI 推荐。

pace=relaxed：在用户指定缓冲上增加 30 分钟，最多 2 个活动。
pace=balanced：保留指定缓冲，最多 3 个活动。
pace=busy：保留指定缓冲，最多 6 个活动。
max_events 可进一步减少数量。缓冲只针对活动之间，不估算出发地到首个活动/末个活动回程。

预算：非严格模式允许未知票价，但仍不能超过已知且已核实的票价小计限制；未知总成本返回 null。严格模式排除未知或仅有指示性价格的活动。预测消费额不是票价。

## 返回结果

- status：ok 或 empty。
- request：实际采用的输入。
- source：检索页数、数量、缓存时间、search_truncated；为 true 表示因页数上限仍可能漏掉后续活动。
- eligible_events：通过单项硬条件的候选，不代表全部都会进入日程。
- validated_itinerary：选中活动 ID、计划区间、估计结束时间标记、有效缓冲、成本和校验状态。
- rejected_events / rejection_counts：单项不合格原因。
- unselected_events：虽单项可用，但因冲突、总预算或数量上限没选中的活动。
- warnings：缺失数据、时间估计、缓存、搜索不完整和算法限制。
- llm_context：可直接传给未来 POST /llm/explanations 的输入。

无可行日程是 HTTP 200 + status=empty，不是成功安排。empty 时 time_constraints_passed 和 budget_verified 均为 false。

time_constraints_passed 仅表示：按供应商报告的时间、用户允许的结束时长估计和固定缓冲，本程序的检查通过；不保证现场时间、实际交通、余票或预算。estimated 标记必须保留到 UI 和解释中。

## 给负责 LLM 的组员

### 偏好理解

未来的 POST /llm/preferences 接收 user_text 和用户 constraints，返回 preferences、clarification_questions、requires_confirmation。用户确认后，再由页面调用 POST /plan。该 LLM 接口尚未实现，由组员负责。

### 日程解释

使用 /plan 返回的 llm_context。静态示例：

- contracts/llm_explanation_request.example.json
- contracts/llm_explanation_response.example.json

llm_context 只附上选中活动的来源记录，避免把所有候选发送给模型增加成本。data_mode 在实际接口中为 live_provider，静态示例为 synthetic_fixture。eligible_events[*].end_local 可为 null，而 validated_itinerary.items[*].planned_end 可能是明确标注的估计，解释不能把它称为官方结束时间。

返回 summary、event_explanations、tradeoffs、warnings。每个选中 event_id 恰好解释一次；拒绝未知/重复 ID。只允许解释理由，不改变原日程时间、地点、价格或活动 ID；不得把 price=null、budget_verified=false 或估计结束时间改成已确认。

若 /plan 返回 empty，先展示排除原因，不调用 LLM 编造日程。没有原始来源 URL 时保留 null 和 PredictHQ event ID；不补造购票链接。

LLM 组员不需要 PredictHQ token，可以用显式测试样例开发；真实联调由提供 /plan 的后端使用自己的环境变量获取活动。

## 实际验证

见 docs/planning_verification.json。本轮验证真实请求、排除后重排、严格预算空结果和网页操作；没有调用 OpenAI。真实活动快照未上传公共仓库。测试场景不是完整最终项目评估。
