# 毕设项目开发

在输入框上方点击「毕设制作」，在输入框位置选择模板并填写题目、基本描述和 Gitee 仓库路径。毕设扩展未就绪时，表单会显示状态并停用提交。项目页会展示模板版本、开发清单、数据库字典、增量 SQL 和交互原型提示词。确认清单后用 Local Codex 生成原型。确认原型后，Agent 会 Fork 正式仓库、初始化独立 PostgreSQL 库、改造脚手架，并调用 Claude Code 开发和验证。交付包含本地工作目录、分支、文件变更和构建测试结果。提交和推送由用户在交付后操作。

## 部署

1. 将独立的 `happain-thesis-creator` 扩展包安装到 Gateway 使用的 Python 环境。两个目录并排开发时，运行 `uv pip install --python backend/.venv/Scripts/python.exe -e ../happain-thesis-creator`。生产部署使用独立包的构建产物。
2. 从根目录的 `.env.example` 复制毕设配置到 `.env`。填写指定管理员 ID、网关主机上的绝对数据目录、Gitee 用户令牌和本机 PostgreSQL 管理 DSN。配置本机设计 MCP 启动器和 Claude Code CLI 的绝对路径，并单独配置 Claude Code 的 Anthropic API Key。平台会在两个阶段分别调用 Local Codex 和 Claude Code。
3. 在根目录 `config.yaml` 已有的 `plugins` 列表中加入下列扩展。将 `my-configured-model` 换成部署中可用的 `models[].name`。重启一个 Gateway 进程。同一数据目录由单个 Gateway 进程使用。

```yaml
plugins:
  - name: happain-thesis-creator
    use: happain_thesis_creator:install
    enabled: true
    host_access:
      model_invocation:
        roles:
          default: my-configured-model
        timeout_seconds: 300
        max_input_chars: 262144
        max_output_chars: 131072
```

本机使用 editable 安装时，安装完常规依赖后用 `make dev SKIP_INSTALL=1` 或 `scripts/start-local.ps1 -SkipInstall` 启动。普通的 `uv sync` 会清理锁文件之外的包，如果已运行同步，请重新安装此扩展。

## 维护模板

在「管理中心 → 毕设模板」填写 Gitee HTTPS 仓库地址、默认分支、PostgreSQL 版本、按顺序执行的 UTF-8 基线脚本、配置文件，以及构建和测试命令。命令是参数数组，例如 `[["npm", "run", "build"]]`。保存、校验后启用。校验记录固定的 Git commit，重新校验会将后续项目切到新的版本。已创建项目沿用创建时的模板快照。

在模板配置文件中可预置 `__THESIS_PROJECT_NAME__`、`__THESIS_PROJECT_SLUG__` 和 `__THESIS_DATABASE_NAME__`，由初始化工具替换。项目构建和测试可通过 `THESIS_DATABASE_URL` 连接独立项目库。请在基线脚本中声明表、约束和必要的初始化数据，项目扩展迁移按数据库字典列出的顺序执行。模板的源码与构建命令会在开发后由本机运行，请使用自己维护的脚手架。

项目记录、评审快照和本地工作目录存放在配置的数据目录。Gitee Fork 会使用令牌账号的个人空间，项目页显示 Gitee 最终返回的仓库地址和可见性。

## 运行交付项目

在 Gateway 主机上，从 Flow 仓库根目录用以下方式启动交付项目。将 `PROJECT_ID` 替换为项目详情页 URL 的最后一段，并按模板选择启动命令。启动器会切换到交付目录，并将项目专用数据库连接传给子进程。

```powershell
backend/.venv/Scripts/python.exe -m happain_thesis_creator.launch --env-file .env PROJECT_ID -- npm run dev
```
