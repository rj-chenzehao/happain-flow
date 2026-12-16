import { throwGatewayApiError } from "@/core/api/errors";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import type { AttachProjectDocumentResult } from "@/core/projects/types";

export async function assetBusinessRequest<T>(
  path: string,
  body?: object,
): Promise<T> {
  const response = await fetch(getBackendBaseURL() + path, {
    method: "POST",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok)
    await throwGatewayApiError(response, "asset_request_failed");
  return (await response.json()) as T;
}

export const attachLibraryAsset = (threadId: string, assetId: string) =>
  assetBusinessRequest<AttachProjectDocumentResult>(
    `/api/threads/${encodeURIComponent(threadId)}/uploads/from-assets/${encodeURIComponent(assetId)}`,
  );
