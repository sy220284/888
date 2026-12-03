# 888 开发工具链

888 原有 `backend/uv.lock`、`frontend/pnpm-lock.yaml`、`mcp-server/uv.lock`、`dev.sh` / `dev.ps1` 和 CI。统一工具链借鉴 777 的「版本清单、按需组件产物、JSON 状态和离线重建」；这些入口保留，业务依赖和锁文件不变。

| 组件 | 自带内容 |
| --- | --- |
| backend | Python 与 uv（固定版本见 [清单](../tools/dev/toolchain-versions.env)），后端锁定依赖缓存；FastAPI、Polars、DuckDB、PyArrow、Tivelo、pytest、Ruff、mypy |
| frontend | Node 与 pnpm（同一版本清单），前端依赖缓存；React、Vite、TypeScript、Vitest |
| mcp | MCP 独立依赖缓存；复用 backend 的 Python 与 uv |

常规开发选 `build`（后端 + 前端），需要 MCP 再选 `full`。在 Linux x86‑64 / WSL2 x64 使用，初次只需 Bash 和支持 tar 安全提取的 Python 3.11+（推荐 3.12）。产物以 Ubuntu 24.04 x64 构建和验收，其他 Linux 发行版以本机检查为准。macOS / Windows 原生方式继续使用 [部署文档](deployment.md) 和现有脚本。Docker、Tesseract（截图 OCR）、桌面原生构建工具和真实行情 / AI 凭据均为独立可选项，不随开发产物安装。

## 用法

```bash
# 输出缺失的 GitHub Actions 组件名（机器可读 JSON）
bash tools/dev/ai-toolchain.sh plan --profile full

# 在本仓库 Actions 的「888 开发工具链」成功运行中下载计划所列产物。
# 后端有两个分片，必须来自同一次运行。每个 ZIP 解到同名子目录。
bash tools/dev/ai-toolchain.sh bootstrap --profile full --artifacts-dir /path/to/artifacts
bash tools/dev/ai-toolchain.sh check --profile full

# 从缓存离线生成各项目的依赖目录，不带入生产数据或凭据
bash tools/dev/ai-toolchain.sh sync --profile full
bash tools/dev/ai-toolchain.sh verify --profile full

# 用安装好的工具运行日常命令（仍约束包管理器离线）
bash tools/dev/ai-toolchain.sh run -- bash dev.sh
bash tools/dev/ai-toolchain.sh run -- uv run --project backend --no-sync tsp --help
```

`status` 是当前状态（同 `check`），`env` 输出环境变量 JSON。默认使用仓库的 `.toolchain/`；可用 `DEV888_STATE_DIR` 指向复用目录。后端拆成两个不超过 350 MiB 的 GitHub 产物。重组后检查 SHA-256，并要求平台、工具清单和该组件的依赖锁指纹与 checkout 一致。只使用本仓库可信 Actions 运行的下载件；校验和检查完整性，并不替代验证产物来源。变更依赖锁后重新下载新组件；旧缓存不会被覆盖。复用已有环境失败时用一个新的 `--state-dir` 重新安装。

`verify` 跑 CLI / API 契约、全部前端测试、生产构建；`full` 另验证 MCP 模块能加载。全量后端、原生桌面和跨平台引擎矩阵仍由现有 CI 执行。工具链本身不启动生产服务、不改配置或系统 PATH。
