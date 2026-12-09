# Demo 网页：真实活动、确认偏好与日程解释

该版本包含 feature/llm 的校验修复与接口；无需另行拼接后端代码。

## 启动

在项目根目录创建本地 `.env`，参考 `.env.example`，填写 `PREDICTHQ_API_TOKEN`、`OPENAI_API_KEY`、`OPENAI_MODEL`。真实模型演示时 `LLM_MODE` 留空。不要提交 `.env`。

```sh
docker compose up --build
```

打开 http://localhost:8501 。API 文档在 http://localhost:8000/docs 。也可按 README 分别启动 FastAPI 与 Streamlit；UI 默认连接端口 8000，可通过 `API_BASE_URL` 覆盖。

## 演示顺序

1. 选择纽约活动日期、类别，点击 Search real events 查看真实来源数据。
2. 在 Plan your day 填写固定日期、可用时间、预算；这些字段不由模型改写。
3. 输入自然语言偏好，点击 Parse preferences with LLM。检查解析内容；有澄清问题时修改表单或文字后重新解析，或放弃解析使用手动偏好。
4. 点击 Confirm and apply parsed preferences，只应用类别、关键词、节奏、软时段及活动数量。
5. 点击 Generate / revise day plan，后端检索 PredictHQ 并执行规则排程，不调用模型。
6. 日程非空时点击 Generate explanation with LLM，只解释当前日程。模型失败不会删除规则日程。
7. 在 Exclude events 选中不想参加的活动，再生成日程并重新请求解释。
8. 下载活动、日程或解释 JSON；修改条件会使旧日程及解释失效，不会自动产生模型费用。

只有两个明确标注 model usage 的按钮会请求模型；确认、输入编辑和下载不请求模型。实际费用取决于所配置模型及供应商账户。

## 验证范围

本次 UI 自动化使用合成活动和脚本回复，覆盖确认前不应用、澄清阻断、软偏好应用、排程/解释顺序、修改条件后清理旧结果、fixture 标记与接口响应契约。真实 FastAPI LLM 路由另用 FixtureClient 验证 UI 契约。完整套件 114 项通过；本次未额外消耗真实 OpenAI 额度，未宣称完成 Docker 运行验证。真实模型/活动链路记录由组员提供，见 docs/llm_verification.json。

网页无需放入 API key；密钥由后端环境提供。此 Streamlit 网页用于演示与联调，后续 Lovable 前端可以复用相同接口。
