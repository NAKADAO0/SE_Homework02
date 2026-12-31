# 命令行使用说明

需要 Python 3.11 或以上版本。PowerShell 设置 `$env:PYTHONPATH = (Resolve-Path .\src).Path`。Linux 和 macOS 设置 `export PYTHONPATH=src`。运行程序和测试只用标准库。

## 不调用外部服务

```sh
python -m se02 --version
python -m se02 demo --scenario direct_pass
python -m se02 demo --scenario repair_pass --json --quiet
python -m se02 demo --scenario always_reject --max-repairs 1
python -m se02 demo --scenario call_failure
python -m se02 acm-review --source src/se02/examples/cses1643_v1.py
```

`demo` 默认使用固定求和示例。四种场景分别演示直接通过、修复后通过、持续拒绝和调用失败。最后两个场景按设计返回非零退出码。课堂题目的 `acm-review` 仅识别配套源码及修复版。

| 退出码 | 含义 |
| --- | --- |
| 0 | 对应版本审查通过 |
| 1 | 调用、执行或存储失败 |
| 2 | 参数、输入或配置错误 |
| 3 | 修复预算耗尽，需人工处理 |

`--json` 将结果输出到标准输出。进度使用标准错误流，添加 `--quiet` 可隐藏进度。用 `run_dir` 与 `final_code_ref` 拼接最终源码路径，并查看 `final_review_ref` 的版本和结论。

## 运行自己的任务

确认题面与代码适合发给所选的模型服务。下列 PowerShell 命令只在当前终端设置密钥。

```powershell
$credential = Read-Host 'API key' -AsSecureString
$env:SE02_API_KEY = [System.Net.NetworkCredential]::new('', $credential).Password
python -m se02 run --task examples/tasks/sum.txt --config config.example.toml
python -m se02 run --task examples/tasks/sum.txt --source examples/sum_v1.py --check-syntax --config config.example.toml
```

仅提供题面时，编码角色生成第一版。提供 `--source` 时，上传内容按原始换行保存为 v1。添加 `--check-syntax` 后，每一次审查都先做编译检查。用 `--max-repairs 0` 只审查，用 `--output-dir` 指定运行父目录。

命令行显式参数优先，随后读取同名的 `SE02_` 环境变量、TOML 与默认值。服务密钥只从 `SE02_API_KEY` 获取。完整配置范围见 [HTTP 模型适配](HTTP_PROVIDER.md)。
