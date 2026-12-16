# 知识短视频

使用管理员账号登录，点击聊天框上方的「视频制作」。表单的字段标签和控件并排显示。可以上传、从素材库选取或复用已经导入的 BGM。选择横屏或竖屏，设置 75–180 秒的时长，再填写主题并提交。再次点击上方高亮的「视频制作」，即可退出视频模式并保留草稿。

视频表单直接向视频 API 创建项目，随后打开项目页供用户审阅和推进制作。视频 worker 从自己的队列领取任务并运行独立的 LangGraph。制作记录、阶段审批和失败重试都在视频项目页管理。

```mermaid
flowchart TD
    A[主题、画幅、时长与 BGM] --> B[内容稿]
    B -->|确认| C[OpenMotion 静态分镜]
    C -->|确认| D[Remotion 交互预览]
    D -->|确认| E[720p 预览]
    E -->|确认| F[1080p 成片]
    F --> G[下载或保存到素材库]
    E -->|提交修改意见并选择阶段| H[生成新版本]
    H --> B
    H --> C
    H --> D
```

内容稿输出中文屏幕文案。FFmpeg 将 BGM 解码成 PCM，NumPy 提取节拍、重音和置信度。分镜任务将节拍时间线和已确认文案交给模型，生成镜头和静态画面，并把分镜版本保存到 OpenMotion。首次生成分镜时绑定安装 ID、工作区和原生项目，修订会在同一个原生项目上保存新版本。停用连接或切换工作区后，从能力中心恢复原连接，再到视频会话重试。

Gateway 通过 LangGraph 执行阶段任务，SQLite 保存排队状态、审批记录和输入版本。Remotion 阶段生成 React 源码、封面和可播放的 HTML 预览，验收后的组件可供复用。720p 和 1080p 使用同一份已确认源码和音轨，由 Gateway 在本机启动 Node.js 和 Remotion，输出 30 fps、H.264 视频和 AAC 音频。Gateway 用 ffprobe 检查分辨率、编码、帧率和时长。

## 本机启用

1. 在 Flow 根目录运行 `uv sync --locked --project backend` 安装 Gateway 依赖。视频工作流随 Gateway 源码提供。
2. 按[资产中心](asset-center.md#启用-cloudflare-r2)启用私有 R2 素材库。准备 Node.js 22 或更高版本、FFmpeg、ffprobe 和 Gateway 主机上的 OpenMotion。
3. 在 Flow 根目录运行以下命令，从锁文件安装本机渲染依赖。首次渲染可由 Remotion 下载浏览器，也可以设置 HAPPAIN_VIDEO_CHROME 指向已安装的 Chrome。已有的全局依赖仍可使用，自定义全局目录通过 HAPPAIN_VIDEO_NODE_MODULES 指定。

   ~~~powershell
   npm ci --prefix backend/app/gateway/video/render
   ~~~

4. 重启 Gateway。在能力中心安装并测试 OpenMotion 连接。Node 和启动器路径可通过根目录 dotenv 配置。

渲染程序和浏览器以 Gateway 所在的操作系统账号运行。视频服务使用单个 Gateway 进程。业务 SQLite 库和每个版本的源码、预览、成片位于 Gateway 数据目录下的 `video_creator`。BGM 原件和节拍分析保存在 R2 的项目归档中，清理素材库的可见副本后仍可回放。成片可直接下载，Gateway 会在后台将其保存到素材库，用户也可在视频页点击「保存到素材库」。迁移时一并保留视频库、本地版本目录、资产索引和 R2 对象。历史项目若仍引用旧 WeKnora 音频，在同一管理员账号下重新上传原始文件，相同内容会复用既有 BGM 标识并更新归档引用。
