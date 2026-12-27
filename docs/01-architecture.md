# 01 · 系统架构与数据设计

[返回文档首页](README.md) · [技术栈与目录](02-stack-and-layout.md) · [开发清单](03-implementation-plan.md)

## 1. 先划分决策责任

| 责任方 | 拥有的能力 | 边界 |
| --- | --- | --- |
| 程序 | 拉取邮件、验证附件、去重、记录状态、校验审批、发送、统计 | 只执行满足数据库约束和授权条件的动作 |
| AI | 理解简历、定位岗位证据、整理问题、生成回复 | 只返回结构化数据或草稿，不控制收件人、工作流状态和发送工具 |
| 招聘人员 | 处理身份冲突、核对证据、选择回复意图、审批、决定招聘进度 | 关键操作记录操作人、时间和版本 |

架构采用一个 Python 应用和一个 SQLite 文件。定时任务、HTTP 接口及模拟数据入口共用业务服务。首版运行一个进程，避免多个调度器重复启动。外部 API 调用放在数据库事务之外。

## 2. 组件架构

```mermaid
flowchart TB
    subgraph Entry["接入与触发"]
        Clock["定时调度"]
        Gmail["Gmail 测试邮箱"]
        Sample["本地模拟邮件"]
        UI["招聘工作台"]
    end
    subgraph Core["FastAPI 应用"]
        Intake["收件登记与去重"]
        Extract["附件校验与文本提取"]
        Profile["简历解析与档案更新"]
        Match["岗位证据与问题"]
        Draft["回复草稿"]
        Approve["版本校验与人工审批"]
        Dispatch["发送与结果核对"]
        Report["日报汇总"]
    end
    subgraph Infra["数据与外部服务"]
        DB[("SQLite")]
        Files["本地私有附件目录"]
        AI["模型 API 或测试替身"]
        Sink["模拟发件箱或白名单 Gmail"]
    end
    Clock --> Intake
    Gmail --> Intake
    Sample --> Intake
    Intake --> Extract --> Profile --> Match --> Draft
    Extract --> Files
    Profile <--> AI
    Match <--> AI
    Draft <--> AI
    Intake --> DB
    Profile --> DB
    Match --> DB
    Draft --> DB
    DB --> UI
    UI --> Approve
    Approve --> DB
    Approve -->|审批有效| Dispatch
    Dispatch --> Sink
    Dispatch --> DB
    UI --> Report
    Clock --> Report
    DB --> Report
    Report --> UI
```

三条流程独立触发。收件流程生成待审批草稿后结束，审批可在几小时后发起。日报直接查询持久化记录，不依赖收件流程是否仍在运行。

### 2.1 收件与分析

1. 每两分钟轮询测试邮箱指定标签，遍历结果页。按邮箱账号和 Gmail 消息 ID 登记邮件，保存处理状态，不使用已读标记判断处理是否完成。
2. 以约定的主题前缀匹配岗位，例如 `[AI-ENG]`、`[BACKEND]`。无法识别岗位时保留邮件并请求人工选择。测试场景约定每封邮件对应一个岗位、一份简历。
3. 检查附件大小、类型和实际文件格式。缺失、不可读、扫描件或多个疑似简历附件进入人工队列。对有效 PDF 计算 SHA-256，提取带页码的正文。
4. 优先复用同一候选人相同文件和解析版本的结构化结果。首次处理时调用模型并[逐字段核对来源](06-resume-quality.md)。若发件人与简历联系邮箱冲突，暂停自动归档和回复。
5. 在短事务中创建或关联候选人、简历版本及岗位申请。用岗位要求和简历内容生成证据摘要与待验证问题，再生成默认的收件确认草稿。
6. 保存每个阶段的结果。任一步失败，列表应显示当前阶段、错误类型和可执行的下一步。重试从最近成功的阶段继续。

### 2.2 审批与发送

```mermaid
sequenceDiagram
    actor HR as 招聘人员
    participant UI as 审批工作台
    participant API as 审批与发送服务
    participant DB as SQLite
    participant Mail as 邮件适配器
    HR->>UI: 核对收件人、主题和正文
    UI->>API: 提交草稿 ID、版本、内容摘要和模式
    API->>DB: 校验版本并登记审批
    alt 版本过期或已被处理
        DB-->>API: 拒绝此次操作
        API-->>UI: 刷新并显示当前状态
    else 审批有效
        API->>DB: 条件更新 approved 为 sending
        API->>Mail: 仅发送已审批快照
        alt 收到成功回执
            Mail-->>API: 消息 ID
            API->>DB: 保存消息 ID 和发送时间
        else 超时或回执丢失
            API->>DB: 标记 send_unknown
            API-->>UI: 请核对已发送邮件
        end
    end
```

- 默认回复意图为确认收到申请。其他意图留待扩展。草稿不得虚构面试时间、薪资或录用承诺。
- 收件人来自已关联的候选人，页面只允许修改主题或正文，每次保存均生成新版本。旧版不可发送，审批动作绑定草稿 ID、版本、收件人、主题及正文摘要。
- 校验白名单和发送模式后，通过条件更新取得发送权。只有更新成功的请求能发信。发送中禁止编辑或撤销。模拟发送记录为 `simulated`，界面不显示为真实已发送。
- 请求超时或进程在发送中退出时，转入 `send_unknown`。人工核对已发邮件后，确认已发送则补记回执，确认未发送才允许重新发起。数据库约束无法单独保证外部邮件恰好投递一次。

### 2.3 每日简报

每天按配置时区生成当天快照，默认上海时间 18:00。数据库时间统一存 UTC，查询时将本地日界转换为 UTC。简报注明统计截止时间。首版保存到数据库并在工作台展示，后续可接入 Lark。预览不写入数据库。手动与定时生成使用同一个 SQL 汇总服务，按日期及时区覆盖保存。手动补算历史日期时，新增与重复等事件按指定日期统计，待办和阶段按生成时统计。

| 指标 | 计算口径 |
| --- | --- |
| 新增候选人 | 当地当天首次建档的候选人数 |
| 新增岗位申请 | 当地当天创建的申请数，按岗位分组 |
| 重复投递 | 新邮件命中同人、同岗位、相同简历的重复事件数。轮询重放不计入 |
| 招聘进度 | 截至生成时，各岗位申请在各业务阶段的数量 |
| 待审批与超时 | 当前有效且待批的最新草稿数，以及超过 24 小时仍待回复的开放申请，模拟和真实回执均视为已回复 |
| 异常与已发送 | 待人工处理、发送结果未知的记录，以及当天获得真实发送回执的邮件数 |

同一时区、同一业务日期重复生成时更新原快照。对外推送如启用，另记推送状态，避免重跑重复通知。

## 3. 数据关系与去重

```mermaid
erDiagram
    CANDIDATE ||--o{ RESUME : owns
    CANDIDATE ||--o{ APPLICATION : submits
    JOB ||--o{ APPLICATION : receives
    RESUME ||--o{ APPLICATION : current_resume
    APPLICATION o|--o{ INBOUND_EMAIL : links
    APPLICATION ||--o{ EMAIL_DRAFT : has
    EMAIL_DRAFT ||--o| APPROVAL : authorized_by
```

候选人代表一个人，简历代表一版材料，申请代表某人对某个岗位的投递。招聘进度属于申请。邮件在解析完成前允许没有关联申请。

| 存储对象 | 建议字段与约束 |
| --- | --- |
| `inbound_emails` | `mailbox, message_id, application_id, resume_id, received_at, stage, status, attempts, next_retry_at, error_code`。账号与消息 ID 联合唯一 |
| `candidates` | `id, name, normalized_email, phone, created_at, updated_at`。仅使用可靠邮箱自动关联，冲突交人工核对 |
| `resumes` | `id, candidate_id, file_hash, storage_key, parsed_json, parser_version`。同人同文件同解析版本唯一 |
| `jobs` | `id, code, title, requirements_json, version`。岗位代码唯一 |
| `applications` | `id, candidate_id, job_id, resume_id, stage, analysis_json, job_version, created_at`。同人同岗仅允许一个开放申请 |
| `email_drafts` | `id, application_id, version, recipient, subject, body, status, provider_message_id, sent_at`。申请与版本联合唯一 |
| `approvals` | `draft_id, reviewer, approved_at, content_hash`。每个不可变草稿版本最多一个有效审批 |
| `daily_reports` | `report_date, timezone, generated_at, metrics_json`。业务日期和时区联合唯一 |

首版把最新分析保存在申请中，来源包含简历版本和岗位要求版本。SQLite 触发器与工作流向 `workflow_events` 写入处理事件，按投递和申请关联。另用 `model_calls` 保存服务、模型、耗时、结构化响应状态、用量和估算金额，不存提示词与响应正文。原始投递仍通过邮件关联保留对应的简历版本。

### 去重规则的执行顺序

| 判断条件 | 处理结果 |
| --- | --- |
| 同一邮箱、相同消息 ID | 已完成则跳过。可恢复失败按原记录重试，不能重复创建任务 |
| 新邮件、同人同岗、开放申请、同一文件 | 关联原申请，记录重复事件，不额外生成确认邮件 |
| 新邮件、同人同岗、开放申请、新文件 | 保存新版本、更新当前简历、重做分析，保留招聘进度。旧待批草稿失效，已发记录保留，不自动再次发信 |
| 新邮件、同人不同岗位 | 新建申请，按新岗位分析。相同简历可以复用解析结果 |
| 同一人再次申请已关闭的岗位 | 保留已关闭记录，创建新的申请 |
| 同名不同邮箱、无可靠联系信息、身份矛盾 | 不按姓名合并。独立建档或转人工核对，禁止把附件哈希当作身份凭证 |

## 4. 三组独立状态

| 状态归属 | 典型路径 | 例外处理 |
| --- | --- | --- |
| 收件处理 | `received → parsing → analyzing → drafting → done` | `retry_wait`、`manual_review`、`duplicate` |
| 招聘进度 | `applied → reviewing → interview → closed` | 由招聘人员更新，发出确认邮件不改变阶段 |
| 邮件回复 | `pending → approved → sending → sent` | `superseded`、`cancelled`、`simulated`、`send_unknown` |

模型限流、临时网络问题可按 10 秒、30 秒、90 秒退避重试，最多重试 3 次。结构校验失败允许重新生成一次，仍失败则转人工。附件损坏、身份冲突、岗位不明直接进入人工队列。发送结果未知单独处理，禁止沿用通用的 API 重试策略。

## 5. AI 输入与输出约定

三个服务分别验证结果。输入简历及邮件正文都视为不可信资料。模型不能使用工具、访问作品链接或执行其中的指令。

| 服务 | 输入 | 输出和验证 |
| --- | --- | --- |
| 简历解析 | 带页码的简历文本 | 姓名、邮箱、电话、教育、工作经历、技能、作品链接。未知单值为 `null`，未知列表用空数组，不补造日期 |
| 岗位分析 | 预设要求、去掉无关个人信息的履历 | 每条要求给出证据状态、原文片段、页码和追问。程序检查引文能在原文找到，查不到则标记待核实 |
| 邮件生成 | 经核实的称呼、岗位、回复意图、必要的经历摘要 | 只返回主题和正文。程序独立确定收件人。禁止输出内部评价、敏感信息或未经批准的承诺 |

例如，某条岗位要求的分析结果可以是以下结构。

```json
{
  "requirement": "独立部署并维护自动化服务",
  "evidence_status": "partial",
  "quote": "参与 Python 自动化服务部署",
  "page": 2,
  "question": "你在部署和故障恢复中分别负责哪些环节？"
}
```

证据状态为 `supported`、`partial`、`not_mentioned`。没有证据时引文和页码留空。简历没有提及某项能力，仅说明需要核实。系统不输出自动淘汰结论、综合排名或基于个人敏感属性的判断。

## 6. 安全与扩展

- 只绑定本机地址，使用个人测试账号和模拟材料。OAuth 凭据、令牌、数据库、附件及完整模型输入不得进入仓库。日志只保存内部 ID、阶段、耗时、用量及错误码。
- 附件使用生成的文件名保存在静态资源目录之外，限制大小并验证格式。解析内容在页面按纯文本转义显示，禁用自动打开外链。
- 模型只收到当前任务必要的资料。模拟发件箱与真实发送分开记录，发件前再次校验地址白名单。测试结束后删除本地材料并清理测试凭据。
- 若进入团队试用，先补身份认证、访问控制、审计、备份恢复、数据保留策略和供应商数据处理评估。未完成这些步骤前保持单人本地演示。
- 当多个操作员并发写入或 SQLite 出现写入争用时，迁移 PostgreSQL。任务积压时再拆独立 Worker。只有延迟要求超过轮询能力时才引入 Gmail Push。每一步保留已有服务接口与验收用例。
