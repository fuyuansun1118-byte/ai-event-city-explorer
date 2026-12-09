# 后端交接：PredictHQ 活动搜索已实现

## 组员需要准备

- Python 3.12，或安装 Docker 后按 README 构建（本轮未验证容器）。
- 在后端的 .env 设置 PREDICTHQ_API_TOKEN；EVENT_PROVIDER 保持 predicthq。
- 不需要 OpenAI key 即可完成真实活动搜索。
- token 不在 GitHub。不要把 .env、token 或包含凭据的日志提交到仓库。

## 已验证的内容

25 项离线测试通过。2026-12-09 运行真实请求，按纽约当地日期 2026-12-10 查询，首批返回 20 条，上游报告总数 344；只代表这次查询。已验证 Streamlit 页面通过实际运行的 FastAPI 搜索，以及缓存复用和无效类别拒绝。

## GET /events

| 参数 | 规则 |
|---|---|
| date | 必填，YYYY-MM-DD，按 America/New_York 当地开始日期筛选 |
| category | 逗号分隔；concerts、performing-arts、sports、festivals、community、expos、conferences |
| keyword | 可选关键词，最长 100 字符；直接传给 PredictHQ q |
| radius_km | 以纽约市中心为圆心，1-50，默认 30；可能覆盖纽约市外附近地区 |
| limit | 每页 1-50，默认 20 |
| page | 0-19，默认 0；每页只向上游请求一次，不自动遍历所有页 |

返回 events、returned_count、upstream_total、has_more、skipped_count、cached、fetched_at 和 notes。
upstream_total 是上游对整项查询的计数；returned_count 是本页清洗后的数量。不要将首批结果称为全部活动。

每条活动包含：id/title/category、start_local/end_local、venue/address、latitude/longitude、time_confidence、source_event_id、source_url、price/price_status。

- start_local/end_local 是带时区偏移的当地时间；end 缺失不补造。
- 午夜开始可能代表实际时刻未知，使用 time_confidence 显示警告。
- price 为 null，price_status 为 unavailable；不能等同于免费。
- 原始活动链接没有返回时 source_url 为 null，不生成虚构购票链接。
- 不暴露 raw provider response、预测消费额、认证头或 token。

## 缓存和错误

每进程内存缓存 5 分钟，最多 128 个查询页；换 token 不复用旧凭据的缓存。重启会清空缓存。多进程部署不共享缓存。

| HTTP | 含义 |
|---|---|
| 200 | 查询完成，包括可能的空结果；查看 notes，空结果可能与试用权限有关 |
| 422 | 日期、类别、半径、分页等输入无效 |
| 429 | PredictHQ 限流，稍后重试 |
| 503 | 后端未配置 token，或上游拒绝凭据/权限 |
| 502 | 上游连接、状态或响应格式异常 |
| 504 | 上游超时 |

## 排程已在后续版本实现

新增 POST /plan，网页支持规则排程、排除活动后重排和 LLM 上下文导出。详细请求/响应、边界和组员分工见 docs/04_PLANNING_AND_LLM_HANDOFF_ZH.md。

## 仍未包含

LLM 推荐/解释服务、最终评估、实际票务和交通确认。当前只支持按已核实价格做预算检查；PredictHQ 缺失价格时不能保证总预算。/health 只表示服务正在运行，不会每次调用外部 API，也不会声称所有 API 已验证。

启动命令及 curl 示例见 README。前端通过 API_BASE_URL 指向后端；同机默认 http://127.0.0.1:8000，Compose 内部使用 http://api:8000。
