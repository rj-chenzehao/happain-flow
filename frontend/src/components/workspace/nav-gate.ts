"use client";

import { useAgentsApiEnabled } from "@/core/agents";
import { useAssetStatus } from "@/core/assets";
import { useAuth } from "@/core/auth/AuthProvider";
import type { NavGateContext } from "@/core/settings/nav-layout";
import { isStaticWebsiteOnly } from "@/core/static-mode";

import { useThesisAccess } from "./thesis-entry";

/**
 * Builds the availability context the sidebar and the customization dialog
 * pass to every registry entry.
 *
 * Each feature hook owns its request and cache.
 */
export function useNavGateContext(): NavGateContext {
  const { user } = useAuth();
  const { enabled: agentsEnabled } = useAgentsApiEnabled();
  const { data: assetStatus } = useAssetStatus();
  const { authorized: thesisAdminEnabled } = useThesisAccess();
  return {
    user,
    staticMode: isStaticWebsiteOnly(),
    agentsEnabled,
    assetsEnabled: Boolean(assetStatus),
    thesisAdminEnabled,
  };
}
