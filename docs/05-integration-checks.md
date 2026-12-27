# 05 · 个人测试账号联调

[项目首页](../README.md) · [验收矩阵](04-validation-and-delivery.md)

A03 和 B07 需要真实账号验证。以下命令在项目根目录执行，使用 Python 3.12 虚拟环境。所有 `backend.verify` 子命令均无发件动作。仅使用本人控制的独立 Gmail 测试账号和虚构资料。

## 1. 确认本机输入

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m backend.verify status
```

`status` 只报告 OAuth 客户端文件、用户令牌、模型密钥和白名单是否已配置，不联网、不验证凭据有效性。配置模板为 [.env.example](../.env.example)，已有 .env 时保留本地配置。不要将任何凭据、私人邮箱或带邮箱的附件提交到仓库。

## 2. 独立验证模型

DeepSeek 用户在本机 .env 设置 `AI_PROVIDER=deepseek`、`DEEPSEEK_MODEL=deepseek-flash` 和 `DEEPSEEK_API_KEY`。OpenAI 用户填入 `OPENAI_API_KEY`，运行 `python -m backend.verify model`。即使应用仍处于离线模式，这个显式命令也会向配置的模型提交仓库 A1 虚构简历的文本，可能产生 API 费用。它复用简历解析与证据校验逻辑，校验失败最多再生成一次。结果还会与 A1 的参考值逐字段对照，差异返回 `reference_mismatch` 和字段名。匹配成功返回 `structured_parse` 和耗时，不读取邮箱或写入候选人库。

## 3. 独立验证 Gmail 收件

1. 在个人 Google Cloud 测试项目启用 Gmail API，配置 OAuth 测试用户和桌面应用客户端，将下载的客户端 JSON 保存为 `var/secrets/client.json`。在 Gmail 建立专用标签 `VAUX-Applications`，只用于这封测试投递。标签是应用的筛选条件，OAuth 只读授权范围覆盖整个测试邮箱。
2. 在 .env 将 `ALLOWED_RECIPIENTS` 设为该测试账号的主地址，只填写一个裸邮箱。保持 `EMAIL_SEND_MODE=dry_run`。
3. 在能打开本机浏览器的终端运行以下命令。授权回调绑定 127.0.0.1 的临时端口，成功后写入 `var/secrets/token.json`。再次成功授权会替换旧的本地令牌。

```bash
python -m backend.verify authorize
python -m backend.verify sample
```

4. 用同一测试账号给自己发一封邮件，主题为 `[AI-ENG] VAUX integration test`，仅附上 `var/checks/application.pdf`，给这封邮件加上专用标签。该 PDF 含本人测试地址，保留在本地。发出后不要重新生成文件，否则文件字节可能变化。
5. 运行 `python -m backend.verify gmail`。命令核对登录账号、发件人、主题、附件原始字节和简历联系邮箱，成功时仅输出校验结果和脱敏消息标识。该命令不会把材料提交给模型。

只验证本人向自己发送的样本时，可省略标签并执行 `python -m backend.verify gmail --self-test`。仅检查最多十条符合条件的邮件。普通收件仍需要专用标签。

## 4. 测试审批和回执

在同意将含测试邮箱的模拟 PDF 文本传给模型后，在 .env 设置以下值。修改配置后重启普通服务，演示入口始终离线。个性化 PDF 没有对应的固定模型输出。

```dotenv
MAIL_SOURCE=gmail
AI_PROVIDER=openai
EMAIL_SEND_MODE=dry_run
DATABASE_URL=sqlite:///./var/integration/talent.db
```

按[启动说明](../README.md)启动普通服务，手动同步并核对详情页。若希望对同一草稿做真实验证，先保留为待批。已经模拟发送的版本不可再次使用，需以新测试投递和独立数据库目录重新开始。

真实测试时停止服务，运行 `python -m backend.verify authorize --with-send` 请求额外发件授权。核对测试地址后将 `EMAIL_SEND_MODE` 改为 `gmail`，重启服务，确认页面标识、收件人和内容。只有手动点击并确认「审批并真实发送」才会发信。此步骤会向测试账号投递真实邮件。

在本机查看与当前数据库对应的已发草稿编号和版本，不输出邮件正文或地址。

```bash
python -c 'import sqlite3; print(sqlite3.connect("file:var/integration/talent.db?mode=ro",uri=True).execute("SELECT id,version FROM email_drafts WHERE status=?",("sent",)).fetchall())'
python -m backend.verify receipt 1
```

将示例中的 1 替换为实际草稿 ID。命令只读核对审批摘要、当前账号、消息回执、收件箱与已发送标签、收件人、主题及正文。另在邮箱人工确认只有一次投递。若已归档、标签缺失、回执不符或状态未知，先检查邮箱，不能据此直接重发。测试后恢复离线配置，按需撤销测试授权并清理专用测试材料。

## 5. 验收记录

每项独立记录日期、是否通过、草稿版本和脱敏标识。缺少凭据时保留「未验证」。[自动化测试](../tests/test_verify.py)使用本地替身覆盖授权、样本、回执与错误分支。
