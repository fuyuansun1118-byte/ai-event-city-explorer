# 公网部署（给 Lovable 前端用的 FastAPI 后端）

部署的只是 API（`app/`）；Streamlit 网页不需要部署。供应商密钥只放在托管平台的环境变量里，**不写进代码、不提交、不发给前端**。

## 1. 部署到 Render（免费套餐即可）

1. 注册并登录 Render，点 **New > Web Service**。
2. 代码来源选 **Public Git Repository**，填 `https://github.com/fuyuansun1118-byte/ai-event-city-explorer`，分支 `main`。
   仓库是公开的，不需要仓库主人安装 Render 的 GitHub 应用；但这种方式不会自动随推送重新部署，更新代码后要在 Render 里点 **Manual Deploy**。
3. Runtime 选 **Docker**（Render 会读取仓库里的 `Dockerfile`），实例类型选 **Free**。
4. **Health Check Path** 填 `/health`。
5. 在 **Environment** 里添加下面的变量，然后创建服务。

| 变量 | 值 | 说明 |
|---|---|---|
| `PREDICTHQ_API_TOKEN` | 你的 PredictHQ token | 只在服务器上 |
| `OPENAI_API_KEY` | 你的 OpenAI key | 只在服务器上 |
| `OPENAI_MODEL` | `gpt-4.1-mini` | 和实验一致 |
| `RATE_LIMIT_ENABLED` | `1` | 开启限流 |
| `CORS_ALLOW_ORIGINS` | Lovable 的预览网址和发布网址，用英文逗号分隔 | 例如 `https://xxx.lovable.app,https://yyy.lovableproject.com`，以实际网址为准，结尾不要加 `/` |
| `LLM_DAILY_REQUEST_LIMIT` | `300`（可改） | 全服务器每天最多的模型请求数 |

**不要设置** `LLM_MODE`（设成 `fixture` 就会返回测试数据）和 `EVENT_SNAPSHOT_PATHS`（设了就会用快照而不是实时数据）。不设置时，`/events` 和 `/plan` 实时查询 PredictHQ，`/llm/*` 真实调用 OpenAI。

可选：`RATE_LIMIT_LLM_PER_MIN`（默认 6）、`RATE_LIMIT_PLAN_PER_MIN`（默认 12）、`RATE_LIMIT_EVENTS_PER_MIN`（默认 20）、`CORS_ALLOW_ORIGIN_REGEX`（预览网址会变时用正则，例如 `https://[a-z0-9-]+\.lovable\.app`）。

部署成功后地址是 `https://<服务名>.onrender.com`，这就是给前端的 API 基础地址。

免费实例一段时间没人访问会休眠，下一次请求要等它重新启动（可能几十秒）；内存里的限流计数在重启后清零。

## 2. 前端怎么调用（Lovable）

- 前端直接请求 `https://<服务名>.onrender.com/...`，请求头只需要 `Content-Type: application/json`。
- **不需要、也不要放任何供应商密钥。** PredictHQ 和 OpenAI 都由后端调用。
- 主要接口：`GET /health`、`GET /events?date=YYYY-MM-DD&category=concerts&limit=10`、`POST /llm/preferences`、`POST /plan`、`POST /llm/explanations`（请求体用 `/plan` 返回的 `llm_context`）。接口文档：`/docs`。
- 被限流时返回 HTTP 429，`{"error": {"code": "RATE_LIMITED", "message": ..., "retryable": true}}`，并带 `Retry-After` 秒数；当天模型请求用完时 `code` 为 `DAILY_LLM_LIMIT`。

## 3. 认证

默认**不需要认证**，保护靠三层：CORS 只允许列出的前端网址从浏览器调用；每个 IP 每分钟限流；全服务器每天的模型请求上限（控制费用）。

可选的 `API_ACCESS_TOKEN`：设置后，除 `/health`、`/deploy/status`、`/docs` 外的请求都要带请求头 `X-API-Key: <token>`。**注意：放在浏览器前端代码里的 token 任何人都能看到，所以它不是秘密。** 只有当前端通过 Lovable 的后端函数（服务器端）转发请求、token 保存在那边的密钥设置里时，才值得开启。

CORS 只限制浏览器；别人用脚本仍然可以调用，所以限流和每日上限才是费用的真正保护。

## 4. 部署后核对

- `GET /deploy/status`：部署的 commit（Render 自动提供 `RENDER_GIT_COMMIT`）、`event_source`（应为 `live_predicthq`）、`llm_mode`（应为 `openai`）、CORS 和限流设置。不包含任何密钥。
- `GET /llm/version`：`prompt_versions.preferences` 应为 `d56bd5eba14370b1`（v2 提示词），`postprocess_version` 应为 `c05fba5ed335cb20`（两条后端规则）。
- 在自己电脑上跑完整检查（会真实调用两次模型，费用不到 1 美分）：

```
python scripts/docker_verify.py --mode live --remote --base-url https://<服务名>.onrender.com --origin https://<你的 Lovable 网址>
```

结果写入 `evaluation/deployment_verification.json`（只有状态码、耗时和设置，不含密钥和活动内容）。
