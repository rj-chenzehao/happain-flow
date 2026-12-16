"use client";

import { useQuery } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import { isStaticWebsiteOnly } from "@/core/static-mode";
import { thesisRequest } from "@/core/thesis-creator";

export function useThesisAccess() {
  const { user } = useAuth();
  const canQuery = user?.system_role === "admin" && !isStaticWebsiteOnly();
  const query = useQuery({
    queryKey: ["thesis", "status", user?.id],
    enabled: canQuery,
    retry: false,
    staleTime: 60_000,
    queryFn: ({ signal }) =>
      thesisRequest<{ available: boolean }>("/status", user!.id, { signal }),
  });
  return {
    userId: user?.id ?? "",
    authorized: canQuery && query.isSuccess,
    available: canQuery && query.data?.available === true,
    pending: canQuery && query.isPending,
    error: query.error,
    refreshing: query.isFetching,
    refresh: query.refetch,
  };
}
