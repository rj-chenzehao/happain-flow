import { useQuery } from "@tanstack/react-query";

import { fetch } from "@/core/api/fetcher";
import { useAuth } from "@/core/auth/AuthProvider";
import { getBackendBaseURL } from "@/core/config";
import { isStaticWebsiteOnly } from "@/core/static-mode";

export type AssetEntry = {
  id: string;
  name: string;
  parent: string;
  kind: "folder" | "file";
  size: number;
  updated: number;
  trashed: number | null;
};

export type AssetStatus = {
  max_size: number;
  chunk_size: number;
  frame_origin: string;
  weknora_configured: boolean;
};

export type AssetPage = {
  items: AssetEntry[];
  breadcrumbs: AssetEntry[];
  next: number | null;
};
export type AssetUpload = {
  id: string;
  name: string;
  parent: string;
  size: number;
  offset: number;
  complete: boolean;
  digests: string[];
};
export type KnowledgeBase = { id: string; name: string; type: string };
export const assetUrl = (path: string) =>
  getBackendBaseURL() + "/api/assets" + path;

export async function assetRequest<T>(
  path: string,
  options?: RequestInit,
): Promise<T> {
  const response = await fetch(assetUrl(path), {
    ...options,
    cache: "no-store",
  });
  if (!response.ok) {
    const error: unknown = await response.json().catch(() => null);
    throw new Error(
      error &&
        typeof error === "object" &&
        "detail" in error &&
        typeof error.detail === "string"
        ? error.detail
        : "request_failed",
    );
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export function assetJson(
  method: "POST" | "PATCH",
  body: unknown,
  signal?: AbortSignal,
): RequestInit {
  return {
    method,
    body: JSON.stringify(body),
    headers: { "Content-Type": "application/json" },
    signal,
  };
}

export function useAssetStatus() {
  const { user } = useAuth();
  return useQuery({
    queryKey: ["assets", "status", user?.id],
    enabled: user?.system_role === "admin" && !isStaticWebsiteOnly(),
    queryFn: ({ signal }) => assetRequest<AssetStatus>("/status", { signal }),
    staleTime: 60_000,
    retry: false,
  });
}

export async function listAssets(
  params: { parent?: string; q?: string; trash?: boolean; offset?: number },
  signal?: AbortSignal,
) {
  const query = new URLSearchParams();
  if (params.parent) query.set("parent", params.parent);
  if (params.q) query.set("q", params.q);
  if (params.trash) query.set("trash", "true");
  if (params.offset) query.set("offset", String(params.offset));
  return assetRequest<AssetPage>("/entries?" + query.toString(), { signal });
}

async function sha256(chunk: ArrayBuffer) {
  const hash = await crypto.subtle.digest("SHA-256", chunk);
  return Array.from(new Uint8Array(hash), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

export async function resumeAssetUpload({
  file,
  session,
  chunkSize,
  signal,
  onProgress,
  name,
  parent,
}: {
  file?: File;
  session: AssetUpload;
  chunkSize: number;
  signal: AbortSignal;
  onProgress: (bytes: number) => void;
  name?: string;
  parent?: string;
}) {
  const path = "/uploads/" + session.id;
  if (session.offset < session.size) {
    if (file?.size !== session.size) throw new Error("select_original_file");
    for (const [index, digest] of session.digests.entries()) {
      signal.throwIfAborted();
      const chunk = await file
        .slice(index * chunkSize, (index + 1) * chunkSize)
        .arrayBuffer();
      if ((await sha256(chunk)) !== digest)
        throw new Error("select_original_file");
    }
    let offset = session.offset;
    while (offset < session.size) {
      signal.throwIfAborted();
      const chunk = await file.slice(offset, offset + chunkSize).arrayBuffer();
      const digest = await sha256(chunk);
      const result: { offset: number } = await assetRequest(path, {
        method: "PATCH",
        body: chunk,
        signal,
        headers: {
          "Content-Type": "application/octet-stream",
          "Upload-Offset": String(offset),
          "X-Chunk-SHA256": digest,
        },
      });
      if (result.offset !== offset + chunk.byteLength)
        throw new Error("upload_offset");
      offset = result.offset;
      onProgress(offset);
    }
  }
  signal.throwIfAborted();
  return assetRequest<AssetEntry>(
    path + "/complete",
    assetJson("POST", { name, parent }, signal),
  );
}

export function assetSize(bytes: number) {
  if (bytes < 1024) return bytes + " B";
  const unit = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), 3);
  return (
    (bytes / 1024 ** unit).toLocaleString(undefined, {
      maximumFractionDigits: 1,
    }) +
    " " +
    ["B", "KiB", "MiB", "GiB"][unit]
  );
}

export function assetCategory(name: string) {
  const ext = name.split(".").at(-1)?.toLowerCase() ?? "";
  if (/^(png|jpe?g|gif|webp|avif|bmp|ico|svg|tiff?|heic)$/.test(ext))
    return "image";
  if (/^(mp4|webm|ogv|mov|mkv|avi|wmv|m4v|mpe?g)$/.test(ext)) return "video";
  if (/^(mp3|wav|ogg|opus|m4a|flac|aac|aiff|wma|amr|ac3)$/.test(ext))
    return "audio";
  if (
    /^(pdf|doc[x]?|xls[x]?|ppt[x]?|od[tsp]|rtf|txt|md|csv|tsv|json|xml|html|yaml|yml|log)$/.test(
      ext,
    )
  )
    return "document";
  return "other";
}

export function assetMessage(error: unknown, zh: boolean) {
  const code = error instanceof Error ? error.message : "request_failed";
  const labels: Record<string, [string, string]> = {
    request_failed: ["操作失败，请重试。", "The request failed. Try again."],
    name_conflict: [
      "同一目录中已有同名项目，请换个名称。",
      "This name already exists in the folder.",
    ],
    invalid_name: [
      "名称包含不支持的字符或首尾空格。",
      "The name has unsupported characters or surrounding spaces.",
    ],
    folder_cycle: [
      "文件夹不能移到它自己的下级目录。",
      "A folder cannot be moved into itself.",
    ],
    missing_entry: [
      "该项目已不存在或已进入回收站。",
      "This item is missing or in the trash.",
    ],
    missing_folder: [
      "该目录已不存在或已进入回收站。",
      "This folder is missing or in the trash.",
    ],
    upload_offset: [
      "另一项上传已推进进度，请重新选择文件继续。",
      "Another upload advanced the offset. Select the file again.",
    ],
    select_original_file: [
      "请选择与已上传部分一致的原文件。",
      "Select the original file to resume this upload.",
    ],
    weknora_import_uncertain: [
      "提交结果未知，请先在 WeKnora 核对文档列表。",
      "The result is unknown. Check the document list in WeKnora before resubmitting.",
    ],
    weknora_import_rejected: [
      "WeKnora 拒绝了导入，请在知识库中检查格式和配置。",
      "WeKnora rejected the import. Check the file format and knowledge base settings.",
    ],
    weknora_file_too_large: [
      "文件超过 WeKnora 的导入大小上限。",
      "The file exceeds the WeKnora import limit.",
    ],
    weknora_login_not_configured: [
      "请在本机配置中填写 WeKnora 账号、邮箱和密码。",
      "Enter the WeKnora username, email, and password in the local configuration.",
    ],
    weknora_login_rejected: [
      "WeKnora 登录失败，请核对本机配置中的账号、邮箱和密码。",
      "WeKnora login failed. Check the configured username, email, and password.",
    ],
    weknora_login_config_changed: [
      "WeKnora 登录配置已更新，请重试。",
      "The WeKnora login configuration changed. Try again.",
    ],
    weknora_session_unavailable: [
      "无法建立 WeKnora 会话，请检查本机服务。",
      "Could not establish a WeKnora session. Check the local service.",
    ],
    weknora_catalog_unavailable: [
      "无法读取 WeKnora 的知识库列表。",
      "Could not load the WeKnora knowledge bases.",
    ],
    missing_upload: ["上传记录已经不存在。", "The upload no longer exists."],
    libreoffice_required: [
      "Gateway 需要安装 LibreOffice 才能预览此文件。",
      "Install LibreOffice on the Gateway host to preview this file.",
    ],
    ffmpeg_required: [
      "Gateway 需要 FFmpeg 才能预览此文件。",
      "FFmpeg is required on the Gateway host to preview this file.",
    ],
    preview_busy: [
      "正在转换其他文件，稍后可以重试。",
      "Other previews are being converted. Try again shortly.",
    ],
    preview_unsupported: [
      "没有可用的预览，请下载原件。",
      "Preview is unavailable. Download the original file.",
    ],
    preview_failed: [
      "预览转换失败，文件可能已损坏、受密码保护或编码不受支持。",
      "Preview conversion failed. The file may be damaged, password protected, or use an unsupported encoding.",
    ],
    attachment_too_large: [
      "文件超过对话附件大小限制。",
      "This file exceeds the conversation attachment limit.",
    ],
    content_missing: [
      "原件缺失或文件大小不匹配。",
      "The original file is missing or incomplete.",
    ],
  };
  return (Object.hasOwn(labels, code) ? labels[code]! : labels.request_failed!)[
    zh ? 0 : 1
  ];
}
