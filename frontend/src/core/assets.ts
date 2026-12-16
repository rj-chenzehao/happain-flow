import { useQuery } from "@tanstack/react-query";

import { parseGatewayApiError, throwGatewayApiError } from "@/core/api/errors";
import { fetch, readCsrfCookie } from "@/core/api/fetcher";
import { useAuth } from "@/core/auth/AuthProvider";
import { getBackendBaseURL } from "@/core/config";
import { isStaticWebsiteOnly } from "@/core/static-mode";

export const MAX_ASSET_BYTES = 1024 * 1024 * 1024;
export const ASSET_KINDS = [
  "image",
  "audio",
  "video",
  "document",
  "other",
] as const;
export const ASSET_SOURCES = [
  "upload",
  "thread",
  "project",
  "video",
  "music",
] as const;
export type AssetKind = (typeof ASSET_KINDS)[number];
export type AssetSource = (typeof ASSET_SOURCES)[number];

export interface AssetEntry {
  id: string;
  name: string;
  parent_id: string | null;
  kind: "file" | "folder";
  category: AssetKind | null;
  media_type: string | null;
  size: number | null;
  source: AssetSource | null;
  created_at: string;
  updated_at: string;
  state: "ready" | "trash" | "purging";
  deleted_at: string | null;
}

export interface AssetPage {
  items: AssetEntry[];
  breadcrumbs: Pick<AssetEntry, "id" | "name">[];
  total: number;
}

export interface AssetListOptions {
  parentId?: string | null;
  search?: string;
  kind?: AssetKind | "folder";
  includeFolders?: boolean;
  source?: AssetSource;
  trash?: boolean;
  offset?: number;
  limit?: number;
}

export const assetUrl = (path: string) =>
  getBackendBaseURL() + "/api/assets" + path;

export function assetsContentUrl(id: string, download = false) {
  return assetUrl(
    "/" +
      encodeURIComponent(id) +
      "/content" +
      (download ? "?download=true" : ""),
  );
}

export async function assetRequest<T>(
  path: string,
  options?: RequestInit,
): Promise<T> {
  const response = await fetch(assetUrl(path), {
    ...options,
    cache: "no-store",
  });
  if (!response.ok)
    await throwGatewayApiError(response, "asset_request_failed");
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export function assetMutation<T>(
  path: string,
  method: "POST" | "PATCH" | "DELETE",
  body?: object,
  signal?: AbortSignal,
) {
  return assetRequest<T>(path, {
    method,
    signal,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
}

export const assetQueryKey = (viewerId: string | undefined) =>
  ["assets", viewerId] as const;

export function useAssetsStatus() {
  const { user } = useAuth();
  return useQuery({
    queryKey: [...assetQueryKey(user?.id), "status"],
    enabled: Boolean(user) && !isStaticWebsiteOnly(),
    queryFn: ({ signal }) =>
      assetRequest<{ available: boolean }>("/status", { signal }),
    staleTime: 60_000,
    retry: false,
  });
}

export function useAssets(options: AssetListOptions, enabled = true) {
  const { user } = useAuth();
  return useQuery({
    queryKey: [...assetQueryKey(user?.id), "list", options],
    queryFn: ({ signal }) => {
      const query = new URLSearchParams({
        limit: String(options.limit ?? 30),
        offset: String(options.offset ?? 0),
      });
      if (options.parentId) query.set("parent_id", options.parentId);
      if (options.search?.trim()) query.set("q", options.search.trim());
      if (options.kind) query.set("kind", options.kind);
      if (options.includeFolders) query.set("include_folders", "true");
      if (options.source) query.set("source", options.source);
      if (options.trash) query.set("trash", "true");
      return assetRequest<AssetPage>("?" + query.toString(), { signal });
    },
    enabled: enabled && Boolean(user) && !isStaticWebsiteOnly(),
    retry: false,
  });
}

export function uploadAsset({
  file,
  name,
  parentId,
  requestId,
  signal,
  onProgress,
}: {
  file: File;
  name: string;
  parentId: string | null;
  requestId: string;
  signal: AbortSignal;
  onProgress: (progress: number) => void;
}): Promise<AssetEntry> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    if (file.size > MAX_ASSET_BYTES) {
      reject(parseGatewayApiError(null, 413, "asset_too_large"));
      return;
    }
    const xhr = new XMLHttpRequest();
    const query = new URLSearchParams({ name, request_id: requestId });
    if (parentId) query.set("parent_id", parentId);
    const abort = () => xhr.abort();
    xhr.open("POST", assetUrl("?" + query.toString()));
    xhr.withCredentials = true;
    xhr.responseType = "json";
    xhr.setRequestHeader(
      "Content-Type",
      file.type || "application/octet-stream",
    );
    const csrf = readCsrfCookie();
    if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf);
    xhr.upload.onprogress = ({ lengthComputable, loaded, total }) => {
      if (lengthComputable && total > 0)
        onProgress(Math.min(100, Math.floor((100 * loaded) / total)));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(xhr.response as AssetEntry);
      } else {
        reject(
          parseGatewayApiError(xhr.response, xhr.status, "asset_upload_failed"),
        );
      }
    };
    xhr.onerror = () => reject(new Error("asset_upload_failed"));
    xhr.onabort = () => reject(new DOMException("Aborted", "AbortError"));
    xhr.onloadend = () => signal.removeEventListener("abort", abort);
    signal.addEventListener("abort", abort, { once: true });
    xhr.send(file);
  });
}
