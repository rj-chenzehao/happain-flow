"use client";

import { SettingsIcon } from "lucide-react";

import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import { openSettingsDialog } from "./settings/settings-dialog-store";
import { useWorkspaceSidebarExpanded } from "./workspace-sidebar-frame";

export function WorkspaceNavMenu() {
  const expanded = useWorkspaceSidebarExpanded();
  const { t } = useI18n();

  return (
    <SidebarMenu className="w-full">
      <SidebarMenuItem>
        <SidebarMenuButton
          type="button"
          size="lg"
          aria-label={t.common.settings}
          className={cn("text-muted-foreground", !expanded && "justify-center")}
          onClick={() => openSettingsDialog("appearance")}
        >
          <SettingsIcon aria-hidden="true" />
          {expanded && <span>{t.common.settings}</span>}
        </SidebarMenuButton>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}
