"use client";

import { useQuery } from "@tanstack/react-query";
import { MusicIcon } from "lucide-react";
import { useRouter } from "next/navigation";

import { Suggestion } from "@/components/ai-elements/suggestion";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import { useI18n } from "@/core/i18n/hooks";

export function MusicEntry({ userId }: { userId: string }) {
  const { locale } = useI18n();
  const router = useRouter();
  const access = useQuery({
    queryKey: ["music-creator", "entry", userId],
    queryFn: async ({ signal }) =>
      (
        await fetch(getBackendBaseURL() + "/api/music-creator/status", {
          signal,
        })
      ).ok,
    retry: false,
  });
  if (!access.data) return null;
  return (
    <Suggestion
      icon={MusicIcon}
      suggestion={locale === "zh-CN" ? "音乐制作" : "Create music"}
      onClick={() => router.push("/workspace/music-creator")}
    />
  );
}
