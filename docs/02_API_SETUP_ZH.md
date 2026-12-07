# API 配置：只在本机填写密钥

## PredictHQ（当前首选待验证数据源）

你已取得 token 后，在本地 .env 中填写：

```dotenv
EVENT_PROVIDER=predicthq
PREDICTHQ_API_TOKEN=你的token
```

也可以运行 `python scripts/configure_keys.py --provider predicthq`，隐藏输入 token；暂时没有 OpenAI key 时按 Enter 跳过。

只验证活动接口（不调用 OpenAI）：

```sh
python scripts/check_apis.py --provider predicthq --live --events-only
```

该命令只向 PredictHQ 官方接口发送一次请求，检查纽约市中心 30 公里、未来 30 天内的活动。
成功收到 HTTP 响应但没有符合日期的活动，不算验证成功；需检查试用地区、日期和 API 权限。
不会将 2019 年样例当成近期活动，也不会把预测消费额当成票价。

官方文档：https://docs.predicthq.com/api/events/search-events
权限查看：https://control.predicthq.com/settings/plans


## Ticketmaster
1. 打开 https://developer.ticketmaster.com/ ，注册或登录开发者账户。
2. 在账户页面创建或查看应用，取得用于 Discovery API 的 API key。
3. 不要把密钥发到聊天或粘贴到 GitHub。

官方文档：https://developer.ticketmaster.com/products-and-docs/apis/discovery-api/v2/

## OpenAI
1. 打开 https://platform.openai.com/api-keys ，使用自己的 API 项目创建密钥。
2. 确认账户具有 API 使用权限及可用额度；本项目不会替你购买额度。
3. 初始配置使用 gpt-4.1-mini，可在 .env 的 OPENAI_MODEL 中修改为账户可用模型。

官方接入说明：https://developers.openai.com/api/docs/quickstart
模型说明：https://developers.openai.com/api/docs/models/gpt-4.1-mini

## 在项目终端中填写

先安装 README 中的依赖，然后运行：

```sh
python scripts/configure_keys.py
python scripts/check_apis.py
python scripts/check_apis.py --live
```

使用 Ticketmaster 时添加 `--provider ticketmaster`；当前默认使用 PredictHQ。

configure_keys.py 使用隐藏输入，将密钥保存到权限为 600 的本地 .env，不回显密钥。
默认检查不访问外部服务。--live 会各发送一次实际请求；LLM 请求可能产生少量 API 费用。
完整检查成功应包含一条真实纽约活动和一条真实模型回复；--events-only 仅检查活动接口；无密钥或无活动时不会宣称全部验证通过。
.env 已加入 .gitignore。对外只上传 .env.example。

本阶段未创建第三方账户、未购买额度，也未取得真实密钥；需要账户持有人完成这些操作。
