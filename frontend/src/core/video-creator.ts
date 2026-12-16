import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

export const videoUrl = (path: string) =>
  getBackendBaseURL() + "/api/video-creator" + path;

export async function videoRequest<T>(
  path: string,
  options?: RequestInit,
): Promise<T> {
  const response = await fetch(videoUrl(path), {
    ...options,
    cache: "no-store",
  });
  if (!response.ok) {
    const body: { detail?: unknown } | null = await response
      .json()
      .catch(() => null);
    throw new Error(
      typeof body?.detail === "string" ? body.detail : "video_request_failed",
    );
  }
  return response.json() as Promise<T>;
}

export function videoJson(value: unknown): RequestInit {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(value),
  };
}

export type Music = { id: string; name: string };
export type VideoStage =
  | "script"
  | "storyboard"
  | "remotion"
  | "preview"
  | "final";
export type VideoTask = {
  id: string;
  stage: VideoStage;
  status: "queued" | "running" | "review" | "failed" | "complete";
  feedback?: string;
  error?: string;
  source_files: string[];
  output: {
    title?: string;
    paragraphs?: string[];
    summary?: string;
    style?: string;
    shots?: {
      start: number;
      end: number;
      screen_text: string;
      visual: string;
      transition: string;
      accent: number | null;
    }[];
    frames?: string[];
    confidence?: number;
    player?: string;
    poster?: string;
    reuse?: { id: string; name: string }[];
    video?: string;
  };
};
export type VideoProject = {
  id: string;
  theme: string;
  ratio: string;
  seconds: number;
  current: string;
  stages: VideoStage[];
  tasks: VideoTask[];
};

export function videoError(error: unknown, zh: boolean) {
  const code =
    error instanceof Error
      ? error.message
      : typeof error === "string"
        ? error
        : "";
  const errors: Record<string, [string, string]> = {
    video_service_unavailable: [
      "视频服务暂不可用，点击「视频制作」重试。",
      "Video service is unavailable. Select Create video to retry.",
    ],
    video_theme_required: ["请填写视频主题。", "Enter a video topic."],
    video_theme_too_long: [
      "主题最多 3000 字。",
      "The topic can contain up to 3,000 characters.",
    ],
    video_bgm_required: ["请选择一首背景音乐。", "Select background music."],
    video_seconds_invalid: [
      "请输入 75–180 之间的整数秒数。",
      "Enter a whole number from 75 to 180 seconds.",
    ],
    video_audio_too_large: [
      "请选择 50 MB 以内的音频。",
      "Choose an audio file under 50 MB.",
    ],
    video_audio_analysis_failed: [
      "音频分析失败。请检查音频格式和时长后重试。",
      "Audio analysis failed. Check the file format and duration.",
    ],
    video_audio_format_invalid: [
      "请选择 MP3、WAV、M4A、FLAC 或 OGG 音频。",
      "Choose an MP3, WAV, M4A, FLAC, or OGG file.",
    ],
    weknora_video_archive_failed: [
      "WeKnora 归档失败。可重传同一文件以继续归档。",
      "WeKnora archiving failed. Upload the same file to resume.",
    ],
    weknora_video_kb_not_configured: [
      "尚未配置视频素材知识库。",
      "The video asset knowledge base is not configured.",
    ],
    openmotion_enable_one_installation: [
      "请在能力中心启用 OpenMotion 连接。",
      "Enable the OpenMotion connection in Capability Center.",
    ],
    openmotion_connection_disabled: [
      "OpenMotion 连接已停用，请启用后重试。",
      "OpenMotion is disabled. Enable it and retry.",
    ],
    openmotion_workspace_unavailable: [
      "无法访问 OpenMotion 工作区。",
      "Could not access the OpenMotion workspace.",
    ],
    openmotion_launcher_missing: [
      "Gateway 找不到 OpenMotion 启动器，请检查部署配置。",
      "The Gateway could not find the OpenMotion launcher. Check deployment settings.",
    ],
    openmotion_required_tools_missing: [
      "当前 OpenMotion 连接缺少制作分镜所需的工具。",
      "The OpenMotion connection is missing required storyboard tools.",
    ],
    openmotion_workspace_changed: [
      "OpenMotion 工作区已变更，请切回原工作区后重试。",
      "Switch back to the original OpenMotion workspace and retry.",
    ],
    openmotion_connection_changed: [
      "OpenMotion 启动器配置已变更，请恢复原连接后重试。",
      "Restore the original OpenMotion connection and retry.",
    ],
    video_outdated_version: [
      "成果已有更新，请审阅最新版本。",
      "The deliverable changed. Review the latest version.",
    ],
    video_invalid_decision: [
      "当前阶段无法执行该操作。",
      "That action is unavailable at this stage.",
    ],
    video_remotion_output_too_long: [
      "模型输出超过长度限制，Remotion 工程尚未生成。请重试。",
      "The model reached its output limit while writing the Remotion project. Retry this stage.",
    ],
  };
  return (
    errors[code]?.[zh ? 0 : 1] ??
    (zh ? "操作失败，请重试。" : "The operation failed. Try again.")
  );
}
