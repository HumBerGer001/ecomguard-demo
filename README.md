# EcomGuard Demo · 文玩拍卖电商合规智能审核平台

一个用于演示的单机轻量 Demo：FastAPI + LangGraph + Redis(fakeredis) + SQLite + DeepSeek API。
不依赖 Docker、Milvus、PostgreSQL、MinIO；四个 Agent 全部保留，新增商家/审核员双端、登录权限隔离、资质文件上传、AI 初筛、审核员待办队列与全链路持久化。

## 功能

| 模块 | 说明 |
|---|---|
| 登录与权限隔离 | 无需密码 / JWT；选择「商家 / 审核员」登录，服务端在 Redis 生成 Session（请求头 `X-Session-Id`）。商家只能访问自己租户+店铺的数据，审核员可查看全部租户与商家店铺。 |
| 统一入口（Orchestrator） | 四类治理业务收敛到一个入口：规则前置拦截五类社交/元问题（零 Token）→ LLM 六标签意图路由（`policy_qa` / `listing_review` / `qualification_audit` / `appeal` / `multi_agent` / `clarify`）→ 单 Agent 直达或 Pipeline 串联。统一 `AgentRequest / AgentResponse` 契约与异常兜底；右侧决策面板展示 route、置信度、mode、request_id 与执行 trace。 |
| Pipeline 串联 | 「资质审核 → 拍品审查」两种形态：① 场景按钮带着拍品资料发起时，审核员确认通过后自动续跑拍品审查；② 自然语言发起（如「我要入驻和田玉并发布拍品」）会持久化一条 Pipeline 计划，点击卡片 CTA 进入资质页并预填类目：AI 初筛不通过立即红色提示原因且不进入审核员队列；初筛通过后等待审核员确认，审核员确认通过后 Pipeline 变为「资质已通过 · 待上传拍品」，资质页和统一入口卡片都会出现「继续下一步：拍品审查」按钮，点击直接进入拍品页并预填类目，提交拍品后 Pipeline 更新为已完成。Pipeline 记录持久化到 Redis，刷新后可恢复。 |
| 商家运行总览 | 深色大屏 Hero、KPI（AI 初筛审核时长 **20s**）、合规能力雷达图、近 7 日审核趋势图、Agent 状态与技术栈。 |
| 审核员工作台 | 全平台租户 / 商家店铺目录（租户 ID、店铺 ID、主体名称）、5 项待办 KPI、**审核处理统计**（累计处理总数 + 资质/拍品/申诉分别处理数与通过/驳回/撤销明细）、治理能力雷达图 + 趋势图、待办任务汇总。 |
| 自动同步（免刷新） | 商家端与审核员端每 3 秒自动轮询：审核员端自动接收新待办并更新待办/已处理统计；商家端资质审核结果、拍品复核结果、申诉证据审核结果自动更新并弹出提示，无需手动刷新页面。 |
| 我的（商家个人中心） | 店铺资料（店铺名、主体、租户平台、租户 ID、店铺 ID）、店铺合规健康度、已获批经营类目（15 类明细）、账号权限说明，以及**资质审核记录 / 拍品审查记录 / 违规申诉记录**三类完整提交记录（含状态、审核意见、时间、文件、问题等）。 |
| 规则问答 | Redis(fakeredis) 存 35 条问答对（含别名共 140 个 key），只做**精确匹配**；未命中调用 DeepSeek 做**通用回答**并提示以平台规则为准。左右等高分栏，右侧内部滚动。 |
| 拍品发布审查 | 15 个文玩垂类目（滋补营养品、奢侈品、翡翠原石/成品、和田玉、琥珀蜜蜡、南红玛瑙、绿松石、文玩核桃、菩提佛珠、古董钟表、书画篆刻、紫砂陶瓷、钱币邮票、古籍善本）。规则轨 + 语义轨 + 证书轨，六维评分、违规定位；**前置校验**：该类目须先通过资质审核（否则 403）；得分 < 80 或转人工/驳回自动进入审核员「低分拍品」队列。 |
| 商家资质审核 | 支持上传营业执照、食品经营许可证、品牌授权书、质检报告、鉴定证书（也提供样例文件按钮）。后端校验扩展名 + 文件头 magic bytes + 大小（64B～10MB）。**AI 三轨初筛**通过后才进入审核员待办；初筛不通过的记录直接退回，不打扰审核员。审核员确认走 LangGraph `interrupt()` / `Command(resume)`，通过后该租户+商家+类目获得拍品发布准入。 |
| 违规申诉 | 五阶段状态机（通知解读→证据提交→事实核验→整改方案→复核报告）。进入「证据提交」阶段自动弹出文件上传卡片，证据上传后进入审核员「申诉证据」队列；审核员判定证据充足可**撤销违规处罚**。 |
| 审核员待办中心 | 三类任务：待确认资质审核（仅 AI 初筛通过）、低分拍品复核、申诉证据审核。页面刷新 / 重新登录后数据不丢。 |
| 持久化 | 业务状态写入 Redis key `ecomguard:state`，同时备份 `data/state_backup.json`；上传文件保存到本地 `uploads/{tenant_id}/{merchant_id}/...`。 |

## 快速开始

```bash
cd D:\workspace\ecomguard-demo

# 已创建 .venv，如没有则：
# python -m venv .venv
# .venv\Scripts\python.exe -m pip install -r requirements.txt

# 1. 编辑 .env，填入你的 DeepSeek API Key
#    DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxx
#    没有 Key 也可以直接跑：把 LLM_MODE=mock 即可（或保留占位符会自动使用 mock）

# 2. 初始化 SQLite 与 Redis(fakeredis) FAQ / 业务状态
.venv\Scripts\python.exe scripts\seed.py

# 3. 启动
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

打开 `http://127.0.0.1:8000`。Windows 也可以双击 `start.bat`。

> 如需重置 Demo：停止服务后删除 `data/state_backup.json` 与 `uploads/` 下的测试文件，重启即可恢复默认 3 租户 / 9 商家与默认资质状态。

## 登录与演示账号

登录页选择身份即可，无需密码：

| 身份 | 可选范围 | 说明 |
|---|---|---|
| 商家 | 3 个租户 × 每个 3 家店铺 | 只能看到并操作自己租户 + 店铺的数据 |
| 审核员 | 全平台 | 查看所有租户 / 商家店铺 ID，处理三类待办 |

默认租户：

- **T001 华东文玩拍卖平台**：M-10086 茗品滋补旗舰店（云南茗品商贸有限公司）、M-10231 瑞丽翡翠原石、M-10305 奢品汇二手奢品
- **T002 华南艺术品拍卖平台**：M-20001 雅集斋文玩、M-20002 琥珀工坊、M-20003 紫砂堂
- **T003 北方文玩拍卖平台**：M-30001 翰墨轩书画、M-30002 津门钱币、M-30003 玉石汇

> 默认仅 `T001 / M-10086` 预置了全类目资质通过（用于直接演示拍品审查）；其他商家发布拍品前需要先走「资质审核 → AI 初筛 → 审核员确认通过」，可用于演示前置校验拦截。

## 演示动线建议

1. **商家登录**：`T001 / M-10086` → 运行总览，讲大屏 KPI（20s）、雷达图、趋势图与四个 Agent。
2. **统一入口**：进入「统一入口」→ 依次体验：
   - 点「你好，你是谁？」→ 规则前置拦截，零 Token 直接回复；
   - 输入「滋补营养品需要什么资质？」→ LLM 路由到 `policy_qa`，单 Agent 直达，右侧展示路由 trace；
   - 点「单 Agent 直达」四个卡片 → 规则问答直接回答，其余返回业务页引导卡片；
   - **自然语言两步 Pipeline（推荐）**：用 **M-10231（瑞丽翡翠原石）** 登录，在统一入口输入「我要入驻和田玉并发布拍品」→ 生成持久化 Pipeline 卡片（待提交资质）→ 点击卡片或回复下方「前往提交资质」→ 资质页顶部显示 Pipeline 上下文并预填类目「和田玉」→ 提交资质：初筛不通过立即红色提示异常且不会进入审核员队列；修改重提后初筛通过并等待审核员确认 → 审核员在审核任务中确认通过 → 商家端资质页自动出现「继续下一步：拍品审查」按钮，统一入口卡片同步变为「资质已通过 · 待上传拍品」并带同款按钮 → 点击后直达拍品审查页（类目已预填）→ 提交拍品后 Pipeline 自动变为已完成。
   - Pipeline 场景：同一页面还可点击「和田玉 · 新类目串联」（带拍品资料，审核员确认后自动续跑第二步）、「滋补营养品 · 已获批直达」（复用资质直接审查）、「奢侈品 · 初筛失败中断」（初筛失败中止）。
3. **规则问答**：点「滋补营养品需要什么资质？」→ 命中 Redis FAQ，右侧展示归一化与来源；再问 FAQ 之外的问题 → 未命中，DeepSeek 通用回答 + 免责提示。
4. **拍品审查**：选「违规样例」→ 智能审查 → 查看六维评分、违规清单；结果自动进入审核员低分复核队列。可再选「合规样例」对比。
5. **资质审核**：选「滋补类目（可过初筛）」→ 查看自动填充的样例文件，或自行上传真实 PDF/JPG/PNG → 提交 → 页面显示「AI 初筛通过 · 等待审核员确认」；再试「奢侈品（跨文档不一致）」→ 直接显示「AI 初筛未通过」，不会进入审核员队列。
6. **违规申诉**：选 `CASE-2026-001` → 开始申诉 → 点「我知道了，请继续」进入「证据提交」→ 自动弹出证据上传卡片，上传 PDF/JPG/PNG 并提交审核员。
7. **双端自动响应演示**（建议用两个浏览器窗口 / 普通 + 无痕，分别登录商家与审核员，全程不刷新）：
   - 商家提交一笔资质审核（AI 初筛通过）后停留在当前页 → 审核员工作台待办数、待办列表在 3 秒内自动出现新任务；
   - 审核员确认通过 / 驳回 → 商家端资质审核结果自动变为「审核通过 / 审核驳回」并弹出提示；
   - 商家提交低分拍品后停留在拍品审查页 → 审核员复核 → 商家页自动更新「审核员已复核」横幅；
   - 商家在申诉证据提交阶段上传证据 → 审核员「申诉证据」Tab 自动出现任务 → 审核员点击「证据充足 · 撤销处罚」→ 商家端申诉页自动出现「已撤销违规处罚」；
   - 审核员工作台「审核处理统计」会同步累计：累计处理总数、资质审核已处理（通过/驳回）、低分拍品已复核（通过/驳回）、申诉证据已审核（撤销/维持）。
8. **我的页面**：商家端点击左侧「我的」→ 查看店铺资料、健康度、已获批类目，以及资质审核 / 拍品审查 / 违规申诉三类提交记录（被驳回、初筛未通过、待确认、已通过都有记录与审核意见）。

## 配置项（.env）

```env
DEEPSEEK_API_KEY=your_deepseek_api_key_here
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
LLM_MODE=api          # api 或 mock
REDIS_URL=            # 留空 = 进程内 fakeredis；填 redis://localhost:6379/0 用真实 Redis
```

> 当 `DEEPSEEK_API_KEY` 为空、仍是占位符，或调用失败时，系统自动回退到 mock 模式，保证 Demo 能稳定演示。
> `.env` 含有密钥，请勿提交到仓库或发给他人；`.env.example` 仅保留占位符。

## 文件上传规则

- 支持格式：`.pdf` / `.jpg` / `.jpeg` / `.png`
- 大小限制：64B ～ 10MB
- 基础校验：扩展名 + 文件头（`%PDF` / `\x89PNG` / `\xff\xd8\xff`）
- 保存路径：`uploads/{tenant_id}/{merchant_id}/qualifications/{qid}/...` 与 `uploads/{tenant_id}/{merchant_id}/appeals/{appeal_id}/...`
- 演示样例按钮通过 `demo_docs` 模拟样例文件，不写入真实字节，但在页面与审核员端显示为「样例」

## 目录结构

```
ecomguard-demo/
├── app/
│   ├── main.py                 # FastAPI 入口
│   ├── config.py               # .env 配置
│   ├── llm.py                  # DeepSeek 调用与 mock 降级
│   ├── db.py                   # SQLite 审计日志
│   ├── faq.py                  # Redis(fakeredis) 精确匹配
│   ├── categories.py           # 15 个类目与资质/拍品要求
│   ├── store.py                # Redis 业务状态（租户/会话/审核记录/申诉）+ JSON 备份
│   ├── samples.py              # 演示样例
│   ├── agents/
│   │   ├── orchestrator.py     # 统一入口：规则拦截 / 六标签路由 / 单 Agent 直达 / Pipeline 串联
│   │   ├── policy_qa.py        # 规则问答 LangGraph
│   │   ├── listing_review.py   # 拍品审查 LangGraph
│   │   ├── qualification_audit.py # 资质审核 LangGraph + AI 初筛 + interrupt/resume
│   │   └── appeal.py           # 申诉五阶段 LangGraph
│   ├── api/routes.py           # 登录/Session/权限隔离/上传/审核员待办 API
│   └── static/                 # 单页前端（index.html / style.css / style-v2.css / app.js）
├── data/
│   ├── faq.json                # 35 条 FAQ（含别名）
│   ├── state_backup.json       # 运行时生成：Redis 业务状态备份
│   └── ecomguard.db            # 运行时生成：SQLite 审计
├── uploads/                    # 运行时生成：上传文件
├── scripts/seed.py
├── requirements.txt
├── .env / .env.example
└── start.bat
```

## API

除 `/api/login/options`、`/api/login` 外，其余接口需要请求头 `X-Session-Id`。

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/login/options` | 公开 | 租户与商家店铺选项 |
| POST | `/api/login` | 公开 | 登录（`role=merchant/reviewer`），返回 Session |
| GET | `/api/me` | 登录 | 当前会话信息 |
| POST | `/api/logout` | 登录 | 注销 Session |
| GET | `/api/overview` | 商家 | 商家 KPI、雷达图、趋势图、模型状态 |
| GET | `/api/categories` | 登录 | 15 个类目 |
| GET | `/api/faq/examples` | 登录 | FAQ 示例问题 |
| POST | `/api/qa/ask` | 登录 | 规则问答（精确匹配 / 通用回答） |
| POST | `/api/orchestrator/run` | 商家 | 统一入口：规则拦截 → 六标签路由 → 单 Agent 直达 / Pipeline 串联 |
| GET | `/api/orchestrator/pipelines` | 商家 | 本店 Pipeline 执行记录（刷新恢复 / 审核确认后自动续跑） |
| GET | `/api/samples` | 登录 | 拍品/资质/申诉样例（申诉案例按商家过滤） |
| POST | `/api/listings/review` | 商家 | 拍品审查（校验类目资质准入，低分转审核员） |
| GET | `/api/merchant/listings` | 商家 | 本店拍品审查记录 |
| POST | `/api/qualifications/submit` | 商家 | 提交资质（multipart 文件上传 + AI 初筛） |
| GET | `/api/merchant/qualifications` | 商家 | 本店资质提交记录 |
| POST | `/api/appeals/start` | 商家 | 开始申诉 |
| POST | `/api/appeals/{id}/chat` | 商家 | 申诉多轮对话 |
| POST | `/api/appeals/{id}/evidence` | 商家 | 上传申诉证据文件并提交审核员 |
| GET | `/api/merchant/appeals` | 商家 | 本店申诉记录（用于刷新恢复） |
| GET | `/api/merchant/records` | 商家 | 「我的」：店铺资料、健康度、已获批类目、三类记录，兼作自动刷新轮询 |
| GET | `/api/reviewer/overview` | 审核员 | 全平台租户/店铺、待办统计、已处理统计、图表 |
| GET | `/api/reviewer/counters` | 审核员 | 轻量轮询接口：待办/已处理计数与待办签名（自动刷新） |
| GET | `/api/reviewer/qualifications` | 审核员 | 待确认资质（仅 AI 初筛通过） |
| POST | `/api/qualifications/{id}/confirm` | 审核员 | 确认/驳回资质（Command resume） |
| GET | `/api/reviewer/listing-tasks` | 审核员 | 低分拍品待复核 |
| POST | `/api/reviewer/listings/{id}/decide` | 审核员 | 拍品复核通过/驳回 |
| GET | `/api/reviewer/appeal-tasks` | 审核员 | 申诉证据待审核 |
| POST | `/api/reviewer/appeals/{id}/decide` | 审核员 | 证据充足撤销处罚 / 证据不足维持处罚 |

## 与生产架构的差异

| Demo | 生产 |
|---|---|
| fakeredis（可选真实 Redis） | Redis |
| 服务端 Session 放 Redis，无 JWT | JWT / OAuth2 + RBAC + 数据权限 |
| SQLite | PostgreSQL（JSONB / RLS / Checkpointer） |
| 本地 `uploads/` | MinIO |
| 规则问答 FAQ 精确匹配 | 可扩展为 BGE-M3 + Milvus 混合检索 + RRF/加权 + bge-reranker |
| MemorySaver | AsyncPostgresSaver |
| 单页原生前端 | Vue3 + Element Plus |

## 注意

- 规则问答按需求只做**问答对精确匹配**，不需要 BGE-M3 / RRF / reranker。
- AI 不做文玩真伪鉴定，资质审核和拍品高风险都需要人工复核。
- 登录只用于演示角色与租户隔离，不校验密码；生产需接入正式认证与鉴权。
- 演示数据是样例/模拟数据，不涉及真实商家 PII。
