# TSP 统一 CLI 用户指南

统一命令 tsp 使用工作台已有的业务接口、权限、数据与计算引擎。它不需要浏览器，不建立第二个行情仓库，不直接改写 Parquet 或模拟盘文件。独立引擎仍可脱离工作台运行。

## 安装与启动

在仓库根目录：

    uv sync --project backend --frozen
    uv run --project backend --no-sync tsp --help
    uv run --project backend --no-sync tsp --version

下面命令用 tsp 简写；可激活 backend/.venv，或将每条 tsp 替换成 uv run --project backend --no-sync tsp。

    tsp start --env-file .env
    tsp status

start 是前台后端服务，Ctrl+C 停止；无需 Node.js 或浏览器。若使用现有 Docker/桌面部署，则不必重复启动服务。Docker 可运行 docker compose exec app uv run --no-sync tsp --help。默认仅监听回环地址，远程连接使用 HTTPS 或 SSH 隧道。

## 认证

Token 模式为默认方式。首次在 Web「设置 → 开放接口」创建最小权限 Token，配置环境变量 TSP_TOKEN；TSP_BASE 默认 http://127.0.0.1:3018。Token 仅能调用 Tier A，服务端 scope 和网络门禁始终有效。没有 Token 时仅可探活、查询接口契约或显式选择管理会话。

管理模式：每条命令在全局参数中指定 --session，交互输入访问密码；无终端时可用环境变量 TSP_PASSWORD。密码和会话不落客户端磁盘，命令结束尝试注销。首次本机初始化：

    tsp init
    tsp --session system sources
    tsp --session system onboard --yes

Docker/远程初始密码按原部署指南预置 AUTH_PASSWORD。不要将密钥写进仓库、命令行历史或 Agent 提示词。

## 日常操作

    tsp market overview
    tsp market regime
    tsp stock search 森源电气
    tsp stock daily 002358.SZ --days 120
    tsp strategy list
    tsp strategy scan 策略ID --yes
    tsp --session data status
    tsp --session data sync --wait --yes
    tsp --session market rotation
    tsp --session stock analyze 002358.SZ --focus "技术走势和风险" --yes
    tsp --session market recap --date 2026-11-30 --yes --output recap.md
    tsp --session ai chat
    tsp --session agent "汇总市场环境和主要板块" --yes
    tsp paper positions --query account=default

所有 --session、--base、--format、--timeout 全局选项放在子命令前。只读 Token 命令须具备对应 scope；管理命令使用 --session。服务端实际数据决定分析结果，无数据或缺权限会报错。市场复盘输出是正文文件；需要在服务端归档时调用 market report-save，字段通过 api describe 查看。

## 功能目录

每组执行 tsp 组名 --help 查看全部短命令；每个叶子命令加 --help 查看参数。

| 命令组 | 功能 |
| --- | --- |
| system | 能力、配置、数据源、AI 配置、Token、任务 |
| data | 同步、补历史、分钟、完整性、修复、重算、任务查询与取消 |
| market | 总览、情绪、主线、梯队、板块、RPS、竞价、龙虎榜、异动、复盘 |
| stock / index | 搜索、日 K、分钟、价位、AI 分析、报告 |
| watchlist | 自选列表、添加、移除、分组、CSV 与截图导入 |
| strategy / signal | 策略管理、扫描、生成、校验、发布、信号库与回放 |
| factor | 因子库、公式校验、试算、创建、组合、检验、挖掘 |
| backtest | 策略回测、流式回测、稳健优化、滚动验证、候选、守护 |
| financial | 财务指标、三表、同步、AI 分析 |
| monitor / paper | 告警、规则、持仓提醒、模拟账户、订单、跟单 |
| ext / research | 扩展表、上传、插件、配置备份、引擎研究、结果导出 |
| ai / agent | 内置 AI 助手，单轮或交互式对话 |
| engine | 转发独立 Tivelo 命令 |

## 参数与接口发现

短命令未单独列出的业务参数通过 --query KEY=VALUE（可重复）、--field KEY=JSON_OR_STRING（JSON 标量/对象/数组或普通字符串）、--body @request.json、--body -（stdin）提交。符号等有前导零的字符串请使用完整标的代码或 JSON 字符串。参数口径以服务端契约为准，CLI 不转换涨跌幅、复权价格、日期或交易费率。

    tsp --session api list --prefix /api/backtest
    tsp api describe POST /api/backtest/strategy/run
    tsp backtest run --body @backtest.json --yes
    tsp --session backtest optimize --query strategy_id=your_strategy --yes
    tsp --session factor mine --body @mining.json --yes
    tsp --session api describe POST /api/monitor-rules
    tsp --session monitor create --body @rule.json --yes
    tsp --session watchlist import --file file=watchlist.csv --yes
    tsp --session api call GET '/api/engine-jobs/{job_id}' --param job_id=your_job
    tsp --session research export your_job your_node --output result.zip

通用 api call 支持实际 OpenAPI 契约内所有 GET/POST/PUT/PATCH/DELETE 接口、模板路径、查询参数、JSON、表单、multipart 上传和文件下载，包括后续由工作台注册的扩展接口。--session api list 使用完整契约；默认只列 Tier A。新增业务接口通常无需新增 CLI 代码。未纳入 OpenAPI 的静态资源和内部接口不会由 CLI 任意访问。

--header 仅接受 Last-Event-ID 用于恢复支持该字段的事件流；不会覆盖认证。--output 默认不覆盖已有文件，显式 --overwrite 才允许覆盖；失败不会把临时文件当成成功制品。输出目录需已存在。

## Agent 与流式任务

    tsp --format json market overview
    tsp --session --format json stock analyze 002358.SZ --yes
    tsp --session agent "查询本地数据并评估市场环境" --yes

普通 JSON 响应一行一个 JSON，流式响应逐行输出事件（NDJSON/SSE 转换为 JSONL）。回测、优化、步进验证及挖掘等有限任务必须收到约定终态事件；文本模式输出最终结果，进度写 stderr。诊断、确认、进度写 stderr。文本模式 JSON 美化，AI 正文逐段输出。退出码：0 成功；1 服务/业务失败；2 参数或契约问题；3 认证/权限；4 传输失败；130 用户中断。个别异步接口返回任务 ID 代表提交成功，并不代表任务已经执行完成；使用任务状态接口核对。data sync --wait 会查询实际终态，失败/超时返回非零。客户端中断不会假称已取消服务端任务。

所有写请求和会提交回测计算的 GET 流式请求需要确认（TTY 提示或 --yes）。AI 助手逐请求强制动作确认，即使 Web 全局开启自动批准。--yes 只确认发起本轮请求，非交互模式对助手动作和轮次继续请求一律拒绝；交互模式可逐项批准。agent 是同一内置助手的单轮机器输出模式，不创建后台子 Agent 或定时任务。旧服务端缺少强制确认契约时，CLI 拒绝执行 AI 助手请求。交互式 ai chat 支持 /clear、/exit，历史只保留当前进程，不覆盖 Web 的会话历史。

## 独立引擎

    tsp engine data -- --help
    tsp engine backtest -- --help
    tsp engine market -- --help
    tsp engine extensions -- --help

这些命令调用已安装的原有引擎入口；其输入文件、快照、授权及输出遵循各引擎说明。

## 验证

    cd backend
    uv run --frozen pytest tests/test_tsp_cli.py tests/test_tsp_cli_contract.py tests/test_assistant_auto_approve.py -q

测试覆盖命令映射、认证与权限、路径安全、结构化输出、流式完成事件、助手确认、文件上传/输出及任务终态。真实数据权限、模型与行情结果需要在用户部署上验证。CLI 没有新增真实证券交易接口，paper 为模拟盘。
