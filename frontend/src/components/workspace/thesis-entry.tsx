"use client";

import { useQuery } from "@tanstack/react-query";
import { GraduationCapIcon } from "lucide-react";
import { useRouter } from "next/navigation";

import { Suggestion } from "@/components/ai-elements/suggestion";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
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
  };
}

export function ThesisEntry() {
  const { locale } = useI18n();
  const router = useRouter();
  const { available } = useThesisAccess();
  if (!available) return null;
  return (
    <Suggestion
      icon={GraduationCapIcon}
      suggestion={
        locale === "zh-CN" ? "毕设项目开发" : "Thesis project development"
      }
      onClick={() => router.push("/workspace/thesis-creator")}
    />
  );
}
