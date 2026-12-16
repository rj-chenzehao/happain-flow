"use client";

import { useQuery } from "@tanstack/react-query";
import { useContext } from "react";

import { AuthQueryScopeContext } from "@/core/auth/query-scope";

import { fetchFeatures, type FeaturesResponse } from "./api";

export function useFeaturesQuery<T>(
  select: (features: FeaturesResponse) => T,
  { enabled = true, staleTime = 15_000 } = {},
) {
  const account = useContext(AuthQueryScopeContext);
  return useQuery({
    queryKey: ["features", account],
    queryFn: ({ signal }) => fetchFeatures(signal),
    select,
    enabled: enabled && account !== null,
    retry: false,
    staleTime,
  });
}
