# 模型适配器

[HttpProvider](../src/se02/providers/http.py) 使用 Python 标准库向配置的 `/chat/completions` 发送非流式 JSON 请求。配置示例见 [config.example.toml](../config.example.toml)。外部调用需要服务商支持所选模型和响应格式。

| 配置项 | 约束 |
| --- | --- |
| base_url | 远程用 HTTPS。本机回环测试可用 HTTP。不接受用户名、密码、查询或片段 |
| model | 显式提供模型名 |
| timeout | 单次套接字超时，单位为秒，大于 0 且不超过 600 |
| max_retries | 单次模型调用额外重试 0 至 3 次，默认 1 |
| retry_delay | 首次重试等待秒数，范围为 0 至 30，随后按指数退避，单次不超过 30 秒 |
| max_repairs | 代码修复预算 0 至 2，与 HTTP 重试次数独立 |

CLI、Web 和[验收脚本](../examples/live_acceptance.py) 共用 HTTP 适配器的构造函数。只有验收脚本会额外指定 `reasoning_effort=low`。密钥只在当前环境提供。命令行参数和 TOML 均不接受密钥。不要将密钥放进题面或源码。

## 失败如何处理

连接中断、超时以及 HTTP 408、429、500、502、503、504 可以按预算重试。鉴权失败、证书错误、重定向、错误格式和超过 2 MiB 的响应不继续重试。拒绝不完整的回复、工具调用、空内容和含有当前密钥的返回结果。单文件任务的每次传输尝试在 `events.jsonl` 中单独记录，标记为 `phase=provider`。

[项目工作台](PROJECTS.md)沿用相同的模型和重试设置。用户消息由角色名和所选项目上下文组成。模型只提交计划、文本替换和审查结论。项目步骤将服务返回的用量保存在 `steps[].usage`，离线样例不请求模型。

若服务返回有效的模型名称及 `prompt_tokens`、`completion_tokens`，事件会保存这三项用量字段。`inspect` 只汇总实际记录到的条目。没有用量的请求仍可能计费，最终费用请以服务商账单为准。

测试中的 HTTP 服务只监听回环地址。可在项目根目录运行 `python -m unittest discover -s tests -p "test_http*.py" -v`。这些测试覆盖传输协议与失败处理，外部服务的可用性和回答质量需另行验证。
