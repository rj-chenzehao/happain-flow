"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FolderPlusIcon } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { assetBusinessRequest } from "@/core/asset-business";
import { assetQueryKey, useAssetsStatus } from "@/core/assets";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

import { assetsError } from "./browser";
import { assetLabels } from "./labels";

export function SaveToAssetsButton({
  path,
  body,
  compact = false,
}: {
  path: string;
  body?: object;
  compact?: boolean;
}) {
  const { locale } = useI18n();
  const { user } = useAuth();
  const status = useAssetsStatus();
  const client = useQueryClient();
  const zh = locale === "zh-CN";
  const label = zh ? "保存到素材库" : "Save to asset library";
  const save = useMutation({
    mutationFn: () => assetBusinessRequest(path, body),
    retry: false,
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: assetQueryKey(user?.id) });
      toast.success(zh ? "已保存到素材库" : "Saved to asset library");
    },
    onError: (error) => toast.error(assetsError(error, assetLabels(locale))),
  });
  if (!status.data?.available) return null;
  return (
    <Button
      type="button"
      size={compact ? "icon" : "sm"}
      variant="ghost"
      title={label}
      aria-label={label}
      disabled={save.isPending}
      onClick={() => save.mutate()}
    >
      <FolderPlusIcon className="size-4" />
      {!compact && label}
    </Button>
  );
}
