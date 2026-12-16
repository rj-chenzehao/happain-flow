import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

export const thesisUrl = (path: string) =>
  getBackendBaseURL() + "/api/extensions/happain.thesis" + path;

export function formText(form: FormData, name: string): string {
  const value = form.get(name);
  return typeof value === "string" ? value.trim() : "";
}

export async function thesisRequest<T>(
  path: string,
  userId: string,
  options?: RequestInit,
): Promise<T> {
  const headers = new Headers(options?.headers);
  headers.set("X-Deerflow-Plugin-Viewer", userId);
  const response = await fetch(thesisUrl(path), {
    ...options,
    headers,
    cache: "no-store",
  });
  if (!response.ok) {
    const body: { detail?: unknown } | null = await response
      .json()
      .catch(() => null);
    throw new Error(
      typeof body?.detail === "string" ? body.detail : "thesis_request_failed",
    );
  }
  return response.json() as Promise<T>;
}

export function thesisJson(body: unknown, method = "POST"): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

export type ThesisTemplateInput = {
  name: string;
  repository: string;
  branch: string;
  postgres_version: string;
  baseline_scripts: string[];
  config_files: string[];
  build_commands: string[][];
  test_commands: string[][];
  enabled: boolean;
};

export type ThesisTemplate = ThesisTemplateInput & {
  id: string;
  validation: { commit: string; checked_at: string } | null;
};

export type ThesisStage =
  | "queued"
  | "analyzing"
  | "needs_input"
  | "plan_review"
  | "designing"
  | "prototype_review"
  | "developing"
  | "completed"
  | "failed";

export type ThesisArtifact = { version: string; name: string };

export type ThesisProject = {
  id: string;
  title: string;
  description: string;
  template_name: string;
  stage: ThesisStage;
  revision: number;
  version: string | null;
  prototype_version: string | null;
  commit: string;
  fork_target: string;
  fork_url: string | null;
  visibility: string | null;
  database_name: string;
  branch: string;
  workspace: string | null;
  error: string | null;
  failed_step: string | null;
  progress: string[];
  verification: {
    passed: boolean;
    commands: { label: string; exit_code: number; output: string }[];
    changes?: string[];
  } | null;
  artifacts: ThesisArtifact[];
  clarification: string | null;
};

export const thesisStages: Record<ThesisStage, [string, string]> = {
  queued: ["等待分析", "Queued"],
  analyzing: ["分析模板", "Analyzing template"],
  needs_input: ["等待补充需求", "Awaiting clarification"],
  plan_review: ["确认清单和 SQL", "Review plan and SQL"],
  designing: ["生成原型", "Generating prototype"],
  prototype_review: ["确认原型", "Review prototype"],
  developing: ["初始化与开发", "Initializing and developing"],
  completed: ["本地交付", "Delivered locally"],
  failed: ["执行失败", "Failed"],
};

export function thesisBusy(stage?: ThesisStage): boolean {
  return (
    stage === "queued" ||
    stage === "analyzing" ||
    stage === "designing" ||
    stage === "developing"
  );
}

export function thesisError(error: unknown, zh: boolean): string {
  const messages: Record<string, [string, string]> = {
    thesis_access_denied: [
      "当前账号没有访问权限。",
      "This account does not have access.",
    ],
    thesis_repository_path_reserved: [
      "该仓库路径已有项目使用。",
      "Another project already uses this repository path.",
    ],
    thesis_template_unavailable: [
      "该模板当前不可用。",
      "This template is unavailable.",
    ],
    thesis_analysis_unavailable: [
      "分析服务尚未配置。",
      "The analysis service is not configured.",
    ],
    thesis_template_file_missing: [
      "模板中找不到指定的初始化脚本或配置文件。",
      "A configured baseline script or configuration file is missing from the template.",
    ],
    thesis_sql_invalid: ["SQL 语法校验失败。", "SQL syntax validation failed."],
    thesis_sql_dependency_invalid: [
      "SQL 引用了尚未创建或模板中不存在的数据表。",
      "SQL references a table that does not exist or has not yet been created.",
    ],
    thesis_gitee_repository_conflict: [
      "Gitee 上的目标仓库已存在或无法关联到当前项目。",
      "The Gitee destination exists or cannot be matched to this project.",
    ],
    thesis_gitee_account_changed: [
      "Gitee 令牌所属账号已变化，请恢复创建项目时的凭据。",
      "The Gitee token account changed. Restore the credentials used when the project was created.",
    ],
    thesis_design_local_codex_unavailable: [
      "设计服务未检测到 Local Codex。",
      "The design service could not find Local Codex.",
    ],
    thesis_design_mcp_unavailable: [
      "设计 MCP 无法连接。",
      "The design MCP is unreachable.",
    ],
    thesis_design_artifact_not_self_contained: [
      "原型引用了外部资源，无法在项目中预览。",
      "The prototype references external resources and cannot be previewed here.",
    ],
    thesis_claude_cli_missing: [
      "找不到 Claude Code CLI，请检查 Gateway 配置中的 CLI 路径。",
      "Claude Code CLI was not found. Check the CLI path in the Gateway configuration.",
    ],
    thesis_claude_api_key_missing: [
      "Gateway 缺少 Claude Code 专用 API Key。",
      "The Gateway is missing its Claude Code API key.",
    ],
    thesis_postgres_version_mismatch: [
      "PostgreSQL 实例版本与模板要求不一致。",
      "The PostgreSQL instance version differs from the template requirement.",
    ],
    thesis_verification_failed: [
      "构建或测试未通过，请查看下方执行结果。",
      "A build or test failed. Review the command results below.",
    ],
    thesis_feedback_required: [
      "请填写修改或补充说明。",
      "Enter your changes or clarification.",
    ],
    thesis_stale_revision: [
      "项目进度已更新，请刷新后重试。",
      "The project has changed. Refresh and try again.",
    ],
  };
  if (error instanceof Error) {
    const message = messages[error.message]?.[zh ? 0 : 1];
    if (message) return message;
    if (
      /^thesis_[a-z_]+$/.test(error.message) &&
      error.message !== "thesis_request_failed"
    ) {
      return (zh ? "操作失败 · " : "Operation failed · ") + error.message;
    }
  }
  return zh ? "操作失败，请重试。" : "The operation failed. Try again.";
}
