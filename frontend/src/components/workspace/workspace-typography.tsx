"use client";

import { useWorkspaceFontSize } from "@/core/settings/hooks";

export function WorkspaceTypography() {
  const fontSize = useWorkspaceFontSize();
  return <span hidden data-workspace-font-size={fontSize} />;
}
