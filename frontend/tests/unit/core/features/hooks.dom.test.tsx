import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

import { fetch } from "@/core/api/fetcher";
import {
  useBrowserControlEnabled,
  useConversationReferencesCapability,
} from "@/core/features/hooks";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
const fetchCapability = rs.mocked(fetch);

function response(enabled: boolean, maxReferences: number) {
  return Response.json({
    agents_api: { enabled: true },
    browser_control: { enabled: true },
    conversation_references: { enabled, max_references: maxReferences },
  });
}

function renderCapability() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return renderHook(
    () => ({
      ...useConversationReferencesCapability(),
      browserControl: useBrowserControlEnabled(),
    }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
}
afterEach(() => {
  cleanup();
  fetchCapability.mockReset();
});

describe("conversation reference discovery", () => {
  it("reads multiple feature hooks through one request", async () => {
    fetchCapability.mockResolvedValueOnce(response(true, 4));
    const { result } = renderCapability();
    await waitFor(() => expect(result.current.enabled).toBe(true));
    expect(result.current.browserControl.enabled).toBe(true);
    expect(fetchCapability).toHaveBeenCalledTimes(1);
  });

  it("distinguishes an initial failure from a confirmed disable and supports retry", async () => {
    fetchCapability.mockRejectedValueOnce(new Error("503 temporary"));
    const { result } = renderCapability();
    expect(result.current.isLoading).toBe(true);
    expect(result.current.isSuccess).toBe(false);
    await waitFor(() => expect(result.current.error).toBeTruthy());
    expect(result.current.isLoading).toBe(false);
    expect(result.current.isSuccess).toBe(false);
    fetchCapability.mockResolvedValueOnce(response(true, 4));
    await result.current.refetch();
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current).toMatchObject({
      enabled: true,
      maxReferences: 4,
      error: null,
    });
  });
  it("marks a successful disabled response as authoritative", async () => {
    fetchCapability.mockResolvedValueOnce(response(false, 0));
    const { result } = renderCapability();
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current).toMatchObject({
      enabled: false,
      isLoading: false,
      error: null,
    });
  });
  it("does not expose a cached enabled capability after a failed refresh", async () => {
    fetchCapability.mockResolvedValueOnce(response(true, 3));
    const { result } = renderCapability();
    await waitFor(() => expect(result.current.enabled).toBe(true));
    fetchCapability.mockRejectedValueOnce(new Error("network unavailable"));
    await result.current.refetch();
    await waitFor(() => expect(result.current.error).toBeTruthy());
    expect(result.current).toMatchObject({
      enabled: false,
      isSuccess: false,
      isLoading: false,
    });
  });
});
