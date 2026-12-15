import { GatewayApiError, throwGatewayApiError } from "@/core/api/errors";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

export type Kind = "embedding" | "rerank";
export type Preset = { id: string; label: string; base_url: string };
export type RetrievalModel = {
  id: string;
  kind: Kind;
  provider: string;
  model: string;
  dimension: number | null;
};
export type WeKnoraSettings = {
  connection: {
    base_url: string;
    tenant_id: string;
    has_retrieve_key: boolean;
    has_manage_key: boolean;
  } | null;
  models: RetrievalModel[];
  presets: Record<Kind, Preset[]>;
  defaults: Record<Kind, string> | null;
};
export type WeKnoraBase = {
  id: string;
  name: string;
  embedding: string | null;
  rerank: string | null;
  shared: boolean;
};

export async function weknoraRequest<T>(
  path = "",
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(
    getBackendBaseURL() + "/api/extensions/weknora-settings" + path,
    {
      method,
      signal,
      ...(body !== undefined && {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    },
  );
  if (!response.ok)
    await throwGatewayApiError(response, "WeKnora request failed");
  return response.json() as Promise<T>;
}

export const weknoraSettingsKey = (userId?: string) =>
  ["weknora-settings", userId] as const;

const stages: Record<string, [string, string]> = {
  admin_required: ["需要管理员权限", "Administrator access required"],
  retrieval_access: [
    "检索连接或权限验证失败",
    "Retrieval connection or permission check failed",
  ],
  model_access: [
    "管理 Key 无法访问模型",
    "Management key cannot access models",
  ],
  create_access: [
    "管理 Key 无法创建知识库",
    "Management key cannot create knowledge bases",
  ],
  connection_keys_required: [
    "请填写检索 Key 和管理 Key",
    "Enter the retrieval and management keys",
  ],
  separate_keys_required: [
    "请为检索和管理使用独立 Key",
    "Use separate retrieval and management keys",
  ],
  embedding_test: [
    "向量模型实测失败，请核对地址、模型 ID 和 Key",
    "Embedding test failed. Check the endpoint, model ID and key",
  ],
  rerank_test: [
    "重排模型实测失败，请核对地址、模型 ID 和 Key",
    "Rerank test failed. Check the endpoint, model ID and key",
  ],
  rerank_scores: [
    "重排模型未返回有效分数",
    "Rerank model did not return valid scores",
  ],
  model_lookup: ["读取 WeKnora 模型列表失败", "Could not read WeKnora models"],
  model_create: [
    "同步模型到 WeKnora 失败",
    "Could not synchronize the model to WeKnora",
  ],
  model_readback: ["WeKnora 模型回读失败", "WeKnora model readback failed"],
  model_selection: [
    "请选择对应类型的已同步模型",
    "Select a synchronized model of the correct type",
  ],
  defaults_required: [
    "请先保存默认向量和重排模型",
    "Save default embedding and rerank models first",
  ],
  settings_changed: [
    "设置已被更新，请重新打开页面后重试",
    "Settings changed. Reload this panel and try again",
  ],
  embedding_binding: [
    "切换向量模型失败，请检查知识库是否为空及 WeKnora 补丁是否可用",
    "Embedding binding failed. Check that the base is empty and the WeKnora patch is available",
  ],
  base_create: [
    "创建知识库失败，重试将核对上次结果",
    "Knowledge base creation failed. Retry will reconcile the previous attempt",
  ],
  document_ingest: [
    "提交文档失败，请核对管理 Key 的文档写入权限",
    "Document submission failed. Verify the management key’s ingest permission",
  ],
};

export function weknoraError(error: unknown, zh: boolean) {
  if (error instanceof GatewayApiError) {
    const stage = Object.hasOwn(stages, error.message)
      ? stages[error.message]
      : undefined;
    if (stage) return stage[zh ? 0 : 1];
    if (error.status === 404)
      return zh
        ? "当前 Gateway 未提供此 WeKnora 接口"
        : "This WeKnora endpoint is unavailable on the Gateway";
  }
  return zh
    ? "请求失败，请检查配置后重试"
    : "Request failed. Check the settings and retry";
}
