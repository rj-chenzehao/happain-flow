# 知识短视频

点击聊天框上方的「视频制作」选项，在输入框内选 BGM、画幅和时长，再填写主题并发送。再次点击选项或使用输入框里的关闭按钮，即可退出视频模式并保留草稿。确认内容稿、静态分镜、Remotion 交互预览及 720p 预览后，页面提供 1080p 成片。每次修改可以从指定环节重新开始。通过的视频工程版本和已验收的组件会保留，便于后续复用。

## 本机启用

1. 在 Gateway 的 Python 环境安装独立的 `happain-video-creator` 包。从并排的两个本地仓库开发时，可在 Flow 根目录运行 `uv pip install --python backend/.venv/Scripts/python.exe ../happain-video-creator`。
2. 沿用 WeKnora 的管理员绑定。在 WeKnora 创建私有素材知识库，将它的 ID 填到 `HAPPAIN_VIDEO_WEKNORA_KB`。准备 FFmpeg、ffprobe、Docker 和 Gateway 主机上的 OpenMotion。
3. 用独立仓库的 `render` 目录构建镜像 `happain-video-renderer:0.1`。必要时设置 `HAPPAIN_VIDEO_DOCKER`。渲染任务使用这个预构建镜像，执行期间关闭容器网络。
4. 重启 Gateway。在能力中心打开 OpenMotion 卡片，安装连接并点击「测试连接」。Node 和启动器路径可通过根目录 dotenv 配置。能力中心使用已安装的 Studio 和该启动器所属的本机工作区。

首版适用于单 Gateway 进程，视频入口使用 `HAPPAIN_ASSETS_OWNER_ID` 配置的管理员账号。视频业务库和产物位于 Gateway 数据目录下的 `video_creator`。所配置的 WeKnora 知识库会保存两份文档。一份无损封装 BGM 原件，回放时恢复原始字节，另一份记录节拍、重音和置信度。改动历史或迁移数据时一并保留业务库、产物目录和 WeKnora 文档引用。

OpenMotion 项目在第一次生成分镜时绑定安装 ID、工作区和原生项目。修订分镜会在同一个原生项目上保存新版本。停用连接或切换工作区后，从能力中心恢复原连接，再在视频会话里重试。
