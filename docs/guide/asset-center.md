# 资产中心

从 Happain 工作区侧栏打开「资产中心」。知识库分页使用本机 WeKnora 官方界面，素材管理分页保存 Gateway 主机上的个人文件。

## 本机部署

当前知识库入口适用于本机 Gateway 与本机 Nginx。使用 `http://localhost:2026` 访问 Happain。Gateway 通过 `http://127.0.0.1:80` 连接 WeKnora，Nginx 在 `localhost:2027` 提供内嵌页面。

1. 在项目的 Gateway dotenv 中设置 `HAPPAIN_ASSETS_OWNER_ID`，值为现有 Happain 管理员的用户 ID。资产 API 只接受这个账号的交互登录会话。如需关掉 Happain 自助注册，将 `auth.local.allow_registration` 设为 `false`。
2. 在仓库根目录创建 `temp/weknora-admission/local.conf`。用密码学随机数生成 32 字节，编码成 64 位小写十六进制，保存为一行 Nginx map 指令 `default "<随机值>";`。该目录处于 Git 忽略范围。文件只需本机 Gateway 与 Nginx 读取，密钥变更后重载 Nginx。
3. 使用 [本机 Compose](../../docker/happain-local/compose.yaml) 运行 WeKnora v0.9.1、文档解析和共享数据服务。业务数据和向量写入 PostgreSQL。文档和附件写入 MinIO 的私有 `weknora` 桶，数据目录绑定到 `D:/aaa/happain-file`。S3 API 和控制台分别使用 9000 和 9001 端口。
4. 在仓库根目录的 `.env` 顶部填写现有 WeKnora 账号的 `HAPPAIN_WEKNORA_USERNAME`、`HAPPAIN_WEKNORA_EMAIL` 和 `HAPPAIN_WEKNORA_PASSWORD`。Gateway 会重新读取保存后的配置。用指定的 Happain 管理员登录或重新连接知识库后，Gateway 调用 WeKnora 的账号密码登录接口，并在 `temp/weknora-local/config.json` 中加密保存令牌。

Gateway 校验每次嵌入访问的 Happain 会话，WeKnora 令牌留在服务端。令牌过期时会刷新并按需重新登录。嵌入页中的退出操作清除 Happain 浏览器会话。连接失败时，检查本机账号配置和容器状态，再从知识库分页重试。

本机编排从 Happain Flow 仓库根目录运行，并从 Git 忽略的 dotenv 加载连接凭据。

```powershell
docker compose --env-file temp/weknora-local/.env -f docker/happain-local/compose.yaml up -d
```

在 `temp/weknora-local/.env` 中设置 `HAPPAIN_LOCAL_BIND_HOST=0.0.0.0` 并重新运行上述命令，可以通过宿主机 IP 访问 PostgreSQL、Redis、WeKnora 原生页面和 API，以及 MinIO S3 API 和控制台。默认绑定 `127.0.0.1`。远程客户端使用 Windows 的实际 IP，入站连接需要所在网络和 Windows 防火墙放行。Flow 内嵌页面使用单独的 Nginx 配置。

## WeKnora MCP

在 WeKnora 的集成配置里添加 MCP Server 端点，选定知识库和需要的工具。知识检索可挑选知识库列表、知识列表与检索能力，按需要增加问答或写入能力。端点创建或轮换时复制它单独生成的 Bearer token。

从资产中心的 MCP 按钮进入 Happain 能力中心，在个人 MCP 连接中添加 HTTP 连接，填入 WeKnora 生成的 `/mcp/<端点 ID>` URL 和 `Authorization: Bearer <端点令牌>`。通过连接测试确认服务能列出工具。Docker 原生入口也可接收相同的端点协议。WeKnora 消费其他 MCP 服务的配置可在嵌入的官方界面中完成。

## 素材管理

- 单文件最大 2 GiB。上传以 4 MiB 分片保存，每片校验 SHA-256。暂停或刷新页面后，从上传队列选择同一原件续传。
- 可以创建文件夹、按名称搜索、筛选、重命名、批量移动和恢复。支持直接下载原件，多个文件可打包为流式 ZIP。回收站中的内容仍占用磁盘。
- 在对话输入区选择「从素材选择」。选择器按当前对话的附件配置计算剩余空间。导入知识库时，从素材管理选中文件和目标，WeKnora 异步解析，导入窗口显示处理状态。
- 浏览器预览图片、常见音视频和 PDF。CSV 与 TSV 使用表格预览，文本显示有界样本。现代 Word、Excel 和 PowerPoint 可使用随仓库提供的 Office 扩展。安装方式和交互限制见 [Office 预览扩展](../../examples/deerflow-extension-office-preview/README.md)。
- 安装本机 LibreOffice 与 FFmpeg 可为旧版 Office、部分媒体格式和现代 Office 生成 PDF 或兼容性预览。可通过 `HAPPAIN_SOFFICE` 和 `HAPPAIN_FFMPEG` 指定程序路径。预览失败时可以下载原件。
- 资产文件、上传进度与 SQLite 目录保存在 Gateway 运行目录的 `users/<用户 ID>/assets/` 下，备份时需同时包含目录库与原件。
