import { useQuery } from "@tanstack/react-query";

import { fetch } from "@/core/api/fetcher";
import { useAuth } from "@/core/auth/AuthProvider";
import { getBackendBaseURL } from "@/core/config";
import { isStaticWebsiteOnly } from "@/core/static-mode";

export type AssetStatus = { frame_origin: string };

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

const sessionErrors: Record<string, [string, string]> = {
  weknora_login_not_configured: [
    "请在根目录 .env 填写 WeKnora 账号、邮箱和密码。",
    "Enter the WeKnora username, email, and password in the root .env file.",
  ],
  weknora_login_rejected: [
    "WeKnora 登录失败，请核对账号、邮箱和密码。",
    "WeKnora login failed. Check the configured username, email, and password.",
  ],
};

export function weknoraSessionMessage(error: unknown, zh: boolean) {
  const code = error instanceof Error ? error.message : "";
  if (Object.hasOwn(sessionErrors, code)) return sessionErrors[code]![zh ? 0 : 1];
  return zh
    ? "无法建立 WeKnora 会话，请检查本机服务后重试。"
    : "Could not establish a WeKnora session. Check the local service and try again.";
}
