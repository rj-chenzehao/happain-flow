---
name: happain-weknora-local
description: 部署、迁移或排查 Happain Flow 的本机 WeKnora 集成。适用于Flow 内嵌 WeKnora、Flow 登录后自动建立 WeKnora 会话，以及共享 PostgreSQL、Redis 和 MinIO 的数据迁移与验收。
---

# Happain Flow 本机 WeKnora

先读 [WeKnora 指南](../../../docs/guide/asset-center.md) 的「本机部署」。核对 [Compose](../../../docker/happain-local/compose.yaml) 和当前机器的服务状态，再按本次请求选择验证步骤。

## 配置与服务

- 在仓库根目录的 `.env` 填写已有 WeKnora 账号的 `HAPPAIN_WEKNORA_USERNAME`、`HAPPAIN_WEKNORA_EMAIL` 和 `HAPPAIN_WEKNORA_PASSWORD`。`HAPPAIN_ASSETS_OWNER_ID` 对应获准打开 WeKnora的 Flow 管理员。用 [配置示例](../../../.env.example) 核对键名。诊断时只报告变量是否有值和登录结果。
- Compose 从 `temp/weknora-local/.env` 取服务连接参数，WeKnora 从 Compose 网络访问 `postgres:5432`、`redis:6379` 的 DB 2 和 `minio:9000` 的私有 `weknora` 桶。宿主机发布端口由同一文件的 `HAPPAIN_LOCAL_BIND_HOST` 控制。设为 `0.0.0.0` 后，用宿主机实际 IP 验证服务，再从另一台机器核对入站防火墙和网络连通性。确认 MinIO 数据目录与桶的应用权限符合当前部署。
- 在仓库根目录运行 `docker compose --env-file temp/weknora-local/.env -f docker/happain-local/compose.yaml ps`。Windows 上若找不到 Docker CLI，先核对 Docker Desktop 的安装位置。查看各服务健康状态，验证 PostgreSQL 查询、Redis ACL 登录和 MinIO 就绪端点。避免输出展开后的 Compose 配置和本机密钥。

## 验证自动登录

1. 从 `http://localhost:2026` 打开 Flow。登录前检查 Gateway、前端及 Nginx 转发。WeKnora 原生入口为 `http://127.0.0.1:80`，嵌入入口为 `http://localhost:2027`。若浏览器报连接失败，先直连各服务定位故障。Next.js 开发模式首次编译可能超过短探测的超时时间。
2. 使用指定管理员完成一次真实 Flow 登录。打开资产中心前检查 Gateway 是否在本次登录后调用 WeKnora 登录或刷新接口，并核对 `temp/weknora-local/config.json` 内加密 `session` 的写入结果。已有会话可能从内存复用。需要验证首次建立会话时，选择起始状态可证明的测试。直接调用 WeKnora 登录只能验证账号和接口。
3. 从「资产中心 → WeKnora」打开内嵌页，确认现有知识库和文档可读。验证文件存储时，再用小测试文件核对上传、下载、MinIO 对象和 PostgreSQL 向量。退出 Flow 后检查嵌入页访问被拒绝。需要验证刷新时，在受控条件下触发 WeKnora 令牌刷新并核对功能恢复。
4. 排查时以 [Gateway 会话适配器](../../../backend/app/gateway/weknora_bridge.py)、[资产路由](../../../backend/app/gateway/routers/assets.py) 和 [本机 Nginx](../../../docker/nginx/nginx.local.conf) 为准。登录被拒绝时核对邮箱、密码以及 WeKnora 返回的用户名。内嵌页被拒绝时核对 Flow 会话、管理员 ID、回环地址和本机准入配置。报告实际观察到的 Flow 登录、令牌状态和页面结果。

## 迁移与回退

- 将源库备份还原到临时端口。使用 [数据库核对脚本](../../../docker/happain-local/verify-postgres.py) 比较源库与目标库的逐表行数、数据摘要、约束、索引和序列。单独核对扩展版本、WeKnora 文档及其向量。正式切换前暂停相关写入，再制作最终备份并核对。
- Windows 原 PostgreSQL 与 Docker PostgreSQL 使用同一宿主端口时，按顺序停止当前服务、确认端口已释放、再启动另一端。使用 `happain_job` 验证切换，保留 Windows 原数据目录和未迁移的数据库。
- 迁移存储前同时检查数据库引用和原文件卷。有文件时先复制到私有桶、校验对象内容并更新目标库引用，再验证原页面可读。[MinIO 绑定脚本](../../../docker/happain-local/bind-weknora-storage.sql) 适用于数据库和原文件卷均已确认没有待迁移文件的情况。
- 验收时检查容器重建后的数据与端口。需要回退时先备份新环境收到的写入，再恢复原端口、应用连接和存储配置。保留原文件卷和迁移备份供核对。
