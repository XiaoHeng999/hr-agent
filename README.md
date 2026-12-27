# VAUX Talent OS

[提交与验收入口](docs/08-submission.md) · [系统架构图](docs/01-architecture.md) · [技术选型与目录](docs/02-stack-and-layout.md) · [交互式架构流程图（下载后打开）](docs/architecture.html)

本机运行的招聘工作台。把投递邮件转换成可核对的候选人档案和岗位证据，人工审批后生成回复，并按业务时区保存招聘日报。默认使用虚构样本，无需账号或 API 密钥。

## 本地启动

使用 Python 3.12，在项目根目录执行。已有虚拟环境且依赖未变时，直接执行最后一行。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

另开终端检查服务，也可以打开 [本地 API 文档](http://127.0.0.1:8000/docs)。

```bash
curl -i http://127.0.0.1:8000/health
```

正常响应为 HTTP 200 和 `{"status":"ok","database":"ok"}`。启动时会创建 `var/talent.db` 并读取 SQLite 表结构。无法读取时返回 HTTP 503，响应中不包含数据库路径或底层错误。程序自动建好 10 张表并按岗位代码加载 AI-ENG 和 BACKEND。重复启动不会覆盖已有岗位。按 Ctrl+C 停止服务。

## 一键重置的离线演示

安装依赖后，另开终端运行 `.venv/bin/python -m backend.demo` 并打开[演示收件箱](http://127.0.0.1:8010/applications)。每次运行使用独立临时目录，按 Ctrl+C 正常退出后清理，再次运行即可重置。常规服务的数据库、发件箱和凭据不会被改动。

初始有四封邮件，包含同人重复、跨岗位申请和图片扫描件。点击同步导入林安的中文简历，五封邮件应产生两位候选人、三条申请、一条重复记录和一条人工待办。审批一封后待批数从三降至二，真实发送数仍为零。演示模式固定离线并把轮询间隔延长到一小时。

## 扩展版演示

运行 `.venv/bin/python -m backend.demo --extended --port 18250` 后打开[扩展工作台](http://127.0.0.1:18250/applications)，同步邮件并打开周宁的申请。可点击指标旁的行号核对单卡测试条件。进入「岗位」可创建岗位或发布新版本。详细配置和评测记录见[解析清单与实测](docs/07-resume-parsing-plan.md)。

## 体验招聘工作台

1. 打开[收件箱](http://127.0.0.1:8000/applications)，点击「同步邮件」。旧版已归档邮件会自动补齐证据和草稿。
2. 点击「查看申请」，逐条查看要求、证据状态、原文页码和追问。点击页码定位到原文。模拟模式按词项匹配并使用称呼和岗位生成模板回复，DeepSeek 或 OpenAI 模式调用结构化分析和生成接口。
3. 修改正文，点击「保存新版本」。配置、内容或版本变化后需重新核对。修改招聘阶段不会发送邮件。关闭申请会取消待批草稿。
4. 确认顶部显示「本地模拟发送」，点击「审批并模拟发送」。回执对应数据库目录下的 `outbox/draft-编号.eml`。再次同步不会重复生成草稿。
5. 发送结果未知时先人工检查发件箱。记录已发回执，或确认未发送后为开放申请创建新版本并重新审批。核对操作自身不会发信。

6. 从顶部打开[招聘日报](http://127.0.0.1:8000/reports/daily)，查看岗位进度并从待办跳转当前队列。未保存时展示实时预览，已保存时先展示快照。点击「更新快照」刷新数据。

默认按 `Asia/Shanghai` 每日 18 点生成，服务需保持运行。可用 `REPORT_TIMEZONE` 和 `REPORT_HOUR` 调整。手动生成示例为 `curl -X POST http://127.0.0.1:8000/reports/daily`。可选查询参数 `day=YYYY-MM-DD`。日期指标使用当地自然日，工作量和阶段使用生成时状态。重新生成历史日报会替换旧快照，无法回溯当时的队列。模拟回执解除超时待办，只有真实回执计入真实发送。

审批人固定为本机操作员 `local-operator`，不提供多人认证。离线端到端验证可执行 `.venv/bin/python -m pytest tests/test_approval.py -q`。已单独验证 Gmail 只读自测与 DeepSeek 真实调用。Gmail 实际发送和 OpenAI 实际请求仍未验证。

## 资料复核和运行监控

- [人才库](http://127.0.0.1:8000/candidates)按人展示全部申请。支持姓名、邮箱、技能、岗位和阶段组合筛选。搜索词使用 POST，避免出现在地址栏。
- 在收件箱点击时间可查看投递事件。详情页提供来源页码、同人其他岗位、历史草稿以及审批与发送时间线。时间线只记录升级后的事件。
- 未收录的文本 PDF 可在人工队列中对照原文录入。[字段核对与边界用例](docs/06-resume-quality.md)说明校验范围及新材料试验方法。请在审批前核对原件。
- [AI 用量](http://127.0.0.1:8000/usage)按业务日、模型和服务统计应用请求、结构化响应数、耗时、token 和估算金额。未得到用量时标记未知，离线模板无模型开销。独立联调命令不计入应用统计。

## 配置与安全

真实联调请先阅读[个人测试账号联调](docs/05-integration-checks.md)。运行 `.venv/bin/python -m backend.verify status` 可在不联网的情况下检查输入是否齐全。

- 默认使用 `fixture / fixture / dry_run`，审批仅写入本地模拟发件箱。
- 配置项见 [.env.example](.env.example)。需要修改时可复制为 `.env`，同名环境变量优先。禁止提交密钥、OAuth 文件和运行数据。
- `DATABASE_URL` 使用 SQLite 文件地址，相对路径从启动目录解析。每条数据库连接都开启外键检查。
- `ALLOWED_RECIPIENTS` 默认留空。真实发送配置只能填写单个测试邮箱，真实发送还需要 MAIL_SOURCE=gmail 和 EMAIL_SEND_MODE=gmail。仅限本机单人测试，请勿公开部署。

## 验证

```bash
.venv/bin/python -m pip check
.venv/bin/python -m pytest -q
```

已验证 Python 3.12、FastAPI 0.168.5、SQLAlchemy 2.0.59、APScheduler 3.11.4、Jinja2 3.1.6、PyMuPDF 1.28.2 和 OpenAI SDK 2.54.0。130 项测试使用临时目录，隔离本地配置、凭据和数据库。覆盖启动、损坏数据库、外键、环境变量优先级、凭据及白名单校验。

直接依赖列在 [requirements.in](requirements.in)，安装使用已锁定的 [requirements.txt](requirements.txt)。修改依赖时可用 `uv pip compile requirements.in --python .venv/bin/python --universal --output-file requirements.txt` 更新锁定文件。

更多信息见[设计与任务导航](docs/README.md)、[系统架构](docs/01-architecture.md)和[目标目录](docs/02-stack-and-layout.md)。

## 离线投递样本

[邮件 M1](fixtures/emails/M1.eml) 包含[双页简历 A1](fixtures/resumes/A1.pdf)。[固定解析结果](fixtures/model_responses/A1.json) 保留了缺失电话和带页码的原文证据。启动时只加载[岗位数据](fixtures/jobs.json)，首次手动同步或轮询时导入候选人。运行 `.venv/bin/python -m pytest tests/test_storage.py -q` 可核对附件、证据和唯一约束。

## 同步与检查

启动后另开终端执行以下命令。

```bash
curl -X POST http://127.0.0.1:8000/sync
.venv/bin/python -c 'import sqlite3; print(sqlite3.connect("var/talent.db").execute("SELECT stage,status,error_code FROM inbound_emails").fetchall())'
```

新库首次同步有 1 封邮件、1 人、1 份简历和 1 条申请，状态为 `done / done`。重复同步或已由轮询导入时增量为零。新消息 ID 再次投递相同材料到同岗才计入 `duplicate`。

- 可用 `FIXTURE_DIR` 指定模拟收件目录。默认每 120 秒轮询，每 5 秒检查未完成任务。临时错误按 10、30、90 秒退避。单进程运行，不同数据库使用独立目录，附件保存在数据库旁的 attachments 目录。
- 离线模式扫描 fixtures/emails 下的 EML 文件，主题前缀使用 [AI-ENG] 或 [BACKEND]。每封支持单个 PDF 或 DOCX，默认上限 10 MB、60000 字符，PDF 最多 30 页。可用 LAYOUT_ENABLED=true 开启布局解析，OCR_ENABLED=true 开启扫描件人工复核。固定模型按文件摘要匹配 fixtures/resumes 下的 PDF 和 model_responses 中的同名 JSON，添加样本后重启。未知样本、无文本或身份冲突转人工。
- Gmail 正式标签轮询仍需独立验证。个人测试环境需提前完成 OAuth 授权，设置 MAIL_SOURCE=gmail，提供客户端文件、已授权的用户令牌 JSON 和专用 Gmail 标签。仅在允许上传模拟简历文本时启用 AI_PROVIDER=deepseek 并设置 DEEPSEEK_API_KEY，或启用 AI_PROVIDER=openai 并设置 OPENAI_API_KEY。验证不同提供方时使用独立数据库目录，已归档消息不会自动重跑。
- 收件时间及投递顺序以系统登记为准。发件人字段与简历邮箱一致仅供模拟环境关联，不能验证真实身份。
