# 02 · 技术选型与目录结构

[返回文档首页](README.md) · [系统架构](01-architecture.md) · [开发清单](03-implementation-plan.md)

## 1. 技术决策

首版选择 **Python 模块化单体 + SQLite + 服务端页面**。目标是让一名开发者能在同一进程里调试收件、审批和定时任务，评审者只需启动一个服务。基础依赖已在 [requirements.txt](../requirements.txt) 锁定。

| 模块 | 首版选型 | 选择依据与局限 |
| --- | --- | --- |
| Web 与 API | Python 3.12、FastAPI、Uvicorn | 请求校验、路由和后台逻辑共用语言。首版单进程运行 |
| 页面 | Jinja2、HTML、少量 CSS 和原生 JavaScript | 一个列表、一个详情页和日报即可完成审批，省去前端构建链。交互变复杂后再引入 React + Tailwind CSS |
| 数据持久化 | SQLite、SQLAlchemy | 本地文件易重置，唯一索引和事务承担去重与状态变更。启用外键并避免长写事务 |
| 输入输出契约 | Pydantic、pydantic-settings | 统一校验配置、HTTP 参数和模型返回值 |
| 邮件 | Gmail API、google-api-python-client、google-auth-httplib2 | 用个人测试账号 OAuth 读取指定标签、获取 MIME 附件，审批后发送 |
| 文本提取 | PyMuPDF | 优先处理可提取文本的 PDF，保留页码。DOCX 可加 python-docx，扫描件转人工 |
| AI | OpenAI Python SDK、Structured Outputs | 用固定结构提取信息与证据。模型名称经环境变量配置，保留离线测试替身 |
| 调度 | APScheduler 3.x | 注册收件轮询和日报任务。在应用生命周期内启动与关闭，运行时仅一个调度器 |
| 测试 | pytest、FastAPI TestClient（httpx2）、临时 SQLite 文件 | 覆盖业务规则、HTTP 接口、模型异常和发送超时，无需真实发信 |
| 配置及交付 | 本地虚拟环境、锁定依赖、环境变量 | 用 README 说明启动步骤。时间允许再补 Docker 和 Lark Webhook |

### 为什么这样取舍

| 备选方案 | 适合的情况 | 本次选择 |
| --- | --- | --- |
| n8n + Lark Base | 团队主要由运营人员维护，现成连接器和企业权限齐备 | 把版本审批、并发发送与失败恢复保留在 Python 和数据库中，减少跨平台调试 |
| n8n + Python | 已有 n8n 实例，需要运营人员修改触发方式或通知渠道 | 未来可由 n8n 调用 Python 接口，数据库仍维护唯一业务状态 |
| Gmail Push | 对实时到达有较高要求，已有 Cloud Pub/Sub 环境 | 先按标签轮询，演示时提供手动立即同步入口 |
| 多 Agent、MCP、向量库 | 需要跨工具动态规划或大规模人才库检索 | 当前收件、分析、审批的顺序已知，使用普通函数和显式状态 |
| PostgreSQL、Redis、独立队列 | 多用户并发、任务积压，或需要独立扩缩容 | 首版先用持久化记录驱动重试，控制部署成本 |

## 2. 仓库结构

以下列出主要模块和运行时目录。

```text
hr-agent/
├── backend/
│   ├── __init__.py
│   ├── main.py                  # 应用入口、路由与调度器生命周期
│   ├── demo.py                  # 临时离线演示
│   ├── verify.py                # 测试授权、样本和只读回执核对
│   ├── config.py                # 配置及安全默认值
│   ├── database.py              # 会话、建表、索引、事务
│   ├── models.py                # ORM 数据模型
│   ├── schemas.py               # 简历、分析、草稿与审批契约
│   ├── api/
│   │   ├── applications.py      # 列表、详情、业务阶段、审批与重试
│   │   ├── directory.py         # 人才库、处理事件、用量统计
│   │   ├── review.py            # 人工核对建档
│   │   ├── reports.py           # 日报展示与快照
│   │   └── operations.py        # 同步与健康检查
│   ├── integrations/
│   │   ├── gmail.py             # OAuth、读取、附件和发送
│   │   ├── openai_client.py     # 模型请求、超时、结构化响应
│   │   └── local.py             # 模拟邮件、固定模型输出
│   ├── services/
│   │   ├── grounding.py         # 字段与原文核对
│   │   ├── timeline.py          # 状态与历史事件
│   │   ├── usage.py             # 计量与费用估算
│   │   ├── documents.py         # 附件检查、摘要和分页面文本
│   │   ├── resume_parser.py     # 简历结构化与结果校验
│   │   ├── deduplication.py     # 身份、材料版本与重复投递
│   │   ├── job_matcher.py       # 要求与证据核对
│   │   ├── email_writer.py      # 意图、主题与正文生成
│   │   └── daily_report.py      # SQL 汇总与日报保存
│   ├── workflows/
│   │   ├── intake.py            # 接收、处理、恢复
│   │   ├── prepare.py           # 岗位分析与待批草稿
│   │   ├── approval.py          # 版本校验、发送权、回执
│   │   └── scheduler.py         # 轮询、失败恢复、定时日报
│   ├── prompts/
│   │   ├── parse.md
│   │   ├── match.md
│   │   └── reply.md
│   ├── templates/
│   │   ├── base.html
│   │   ├── inbox.html
│   │   ├── application.html
│   │   └── report.html
│   └── static/
│       ├── app.js
│       └── app.css
├── fixtures/
│   ├── emails/                  # 虚构邮件和消息 ID
│   ├── scenarios/               # 扩展测试投递
│   ├── resumes/                 # 模拟简历 PDF
│   ├── jobs.json                # 岗位代码与要求
│   └── model_responses/         # 固定模型返回，含异常样例
├── tests/
│   ├── conftest.py              # 临时数据库与外部服务替身
│   ├── test_grounding.py
│   ├── test_workspace.py
│   ├── test_intake.py
│   ├── test_storage.py
│   ├── test_config.py
│   ├── test_health.py
│   ├── test_approval.py
│   ├── test_reports.py
│   └── test_verify.py
├── var/                         # 运行时生成，整体忽略，禁止提交
│   ├── talent.db
│   ├── attachments/
│   ├── outbox/
│   └── secrets/
├── docs/
│   ├── README.md
│   ├── 01-architecture.md
│   ├── 02-stack-and-layout.md
│   ├── 03-implementation-plan.md
│   ├── 04-validation-and-delivery.md
│   ├── 05-integration-checks.md
│   └── 06-resume-quality.md
├── .env.example                 # 仅占位值
├── .gitignore
├── requirements.in              # 直接依赖及版本范围
├── requirements.txt             # 验证后锁定依赖
└── README.md                    # 安装、启动、测试、重置与验证范围
```

## 3. 模块如何协作

- **入口**　HTTP 路由和调度器只负责校验输入、触发工作流及展示结果。手动同步与定时轮询调用同一个函数。
- **工作流**　确定步骤顺序、短事务边界和失败恢复。审批和收件各自独立。定时任务不自动批准邮件。
- **业务服务**　输入输出使用结构化对象，去重规则、岗位要求与邮件策略可以单独测试。
- **外部适配器**　封装 Gmail、模型和模拟环境。把外部错误区分为可重试、需人工处理、发送结果未知。
- **数据存储**　模型与索引约束负责守住唯一性。打开数据库事务期间不等待模型或网络响应。

建议只为实际会替换的外部依赖定义接口。

| 依赖 | 最小接口 | 测试替身 |
| --- | --- | --- |
| 邮件源 | `list_messages()`、`get_message(id)` | 从 `fixtures/emails/` 加载与 Gmail 归一化后相同的对象 |
| 模型 | `parse_resume(text)`、`match(profile, job)`、`write_reply(context)` | 返回固定 JSON，或模拟拒答、错误结构、限流 |
| 发件器 | `send(approved_snapshot)` | 写入本地 outbox，测试时记录调用次数或模拟回执丢失 |
| 时间 | `now_utc()` | 固定时刻，测试超时待办与跨日统计 |

## 4. 页面与 API 契约

页面使用 GET，变更由前端调用 JSON 接口。所有状态变更使用 POST 或 PATCH。仅开放本地访问，校验请求来源并保护变更操作免受跨站请求。

| 方法与路径 | 行为 | 关键约束 |
| --- | --- | --- |
| `GET /candidates`、`POST /candidates/search` | 人才库与检索 | 按人分页，搜索词放在请求体 |
| `GET /intake/{id}/events` | 投递时间线 | 仅显示工作流记录 |
| `GET /intake/{id}/review`、`POST /intake/{id}/review` | 逐字段对照建档 | 限符合条件且未关联申请的文本简历 |
| `GET /usage` | 模型用量统计 | 日期按业务时区计算 |
| `GET /health` | 查看服务、数据库连接状态 | 不输出密钥和凭据路径 |
| `POST /sync` | 触发一次收件处理 | 与定时任务共享去重逻辑 |
| `GET /applications` | 查看申请和未关联邮件异常 | 支持岗位、状态筛选 |
| `GET /applications/{id}` | 查看候选人、证据、原文和最新草稿 | 明确显示当前版本及发送状态 |
| `PATCH /applications/{id}` | 人工更新招聘阶段 | 不隐式触发回复 |
| `POST /intake/{id}/retry` | 补充岗位或重试可恢复的处理任务 | 不接受发送结果未知的邮件 |
| `POST /applications/{id}/drafts` | 生成或保存新版本 | 传入基础版本，旧审批失效 |
| `POST /drafts/{id}/approve-and-send` | 审批当前版本并执行一次受限发送 | 传入预期版本，服务器决定实际收件人，版本冲突返回 409 |
| `POST /drafts/{id}/reconcile` | 人工记录未知发送结果 | 仅处理当前未知版本，确认未发出后重新审批 |
| `POST /reports/daily` | 手动生成指定业务日的快照 | 与定时任务共享统计函数 |
| `GET /reports/daily` | 查看日报 | 标明业务日期、时区、截止时间 |

## 5. 环境配置与运行模式

以下为 [.env.example](../.env.example) 的默认值。已支持离线同步，模拟发送已通过，Gmail 收发和 OpenAI 仅经模拟验证。示例地址使用保留域名，实际发信前只能改成自己的测试邮箱。

```dotenv
MAIL_SOURCE=fixture
AI_PROVIDER=fixture
EMAIL_SEND_MODE=dry_run
ALLOWED_RECIPIENTS=
DATABASE_URL=sqlite:///./var/talent.db
OPENAI_API_KEY=
OPENAI_MODEL=gpt-5.4-mini
GMAIL_CLIENT_FILE=./var/secrets/client.json
GMAIL_TOKEN_FILE=./var/secrets/token.json
GMAIL_LABEL=VAUX-Applications
POLL_SECONDS=120
REPORT_TIMEZONE=Asia/Shanghai
REPORT_HOUR=18
MAX_ATTACHMENT_MB=10
```

| 验证目标 | MAIL_SOURCE | AI_PROVIDER | EMAIL_SEND_MODE |
| --- | --- | --- | --- |
| 无需账号的离线回放 | fixture | fixture | dry_run |
| 真实模型解析模拟简历 | fixture | openai | dry_run |
| 真实收件与审批预演 | gmail | openai | dry_run |
| 端到端测试发送 | gmail | openai | gmail |

真实模式缺少凭据或白名单时拒绝发送并显示原因。禁止无提示切换到模拟模式。发件只允许单一、规范化后精确匹配的测试收件人，禁用抄送、密送和任意 Reply-To 覆盖。附件、页面和日志均不得泄露令牌。

## 6. 本地启动

以下命令已通过单进程启动验证，更多说明见[根目录 README](../README.md)。默认无需创建 `.env`。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

启动时自动创建 SQLite 业务表并加载两个示例岗位。另开终端激活相同虚拟环境后运行 `python -m pytest -q`。当前测试使用临时数据库。重置演示只操作独立的模拟数据目录，不删除真实 Gmail 邮件或 OAuth 凭据。

## 7. 实现参考

- [Gmail 邮件列表及标签查询](https://developers.google.com/workspace/gmail/api/guides/list-messages) 和 [Gmail 发送邮件](https://developers.google.com/workspace/gmail/api/guides/sending) 用于 A03、A06、B07。
- [Gmail Push 与 Cloud Pub/Sub](https://developers.google.com/workspace/gmail/api/guides/push) 供后续降低轮询延迟时参考。
- [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs/) 和 [模型说明与价格](https://developers.openai.com/api/docs/models/gpt-5.4-mini) 用于 A08、B01、B03 和 C06。
