"use client";

import { useQuery } from "@tanstack/react-query";
import {
  BookOpenIcon,
  ExternalLinkIcon,
  RefreshCwIcon,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  type AssetStatus,
  weknoraSessionMessage,
  assetRequest,
  useAssetStatus,
} from "@/core/assets";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

import { WorkspaceSidebarTrigger } from "../workspace-sidebar-trigger";

function KnowledgeConsole({
  status,
  viewer,
  zh,
}: {
  status: AssetStatus;
  viewer: string;
  zh: boolean;
}) {
  const [revision, setRevision] = useState(0);
  const ready = useQuery({
    queryKey: ["assets", "weknora-session", viewer],
    queryFn: async ({ signal }) => {
      await assetRequest<void>("/weknora/session", { signal });
      return true;
    },
    retry: false,
  });
  const src = status.frame_origin + "/platform/knowledge-bases";
  if (ready.isError || ready.isPending)
    return (
      <section className="bg-card flex min-h-64 flex-col items-center justify-center gap-4 rounded-xl border p-6 text-center text-sm">
        <BookOpenIcon className="text-muted-foreground size-8" />
        <p className="text-muted-foreground">
          {ready.isError
            ? weknoraSessionMessage(ready.error, zh)
            : zh
              ? "正在连接 WeKnora…"
              : "Connecting to WeKnora…"}
        </p>
        {ready.isError && (
          <Button
            variant="outline"
            size="sm"
            onClick={() => void ready.refetch()}
          >
            <RefreshCwIcon />
            {zh ? "重试连接" : "Try again"}
          </Button>
        )}
      </section>
    );
  return (
    <section className="bg-card overflow-hidden rounded-xl border">
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2 sm:px-4">
        <span className="flex items-center gap-2 text-sm font-medium">
          <BookOpenIcon className="text-muted-foreground size-4" />
          WeKnora
        </span>
        <div className="flex flex-wrap justify-end gap-1">
          <Button variant="ghost" size="sm" asChild>
            <Link
              href="/workspace/capabilities?tab=plugins"
              title={
                zh ? "打开 Happain 的 MCP 连接" : "Open Happain MCP connections"
              }
            >
              MCP
            </Link>
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => setRevision((n) => n + 1)}
            aria-label={zh ? "刷新知识库" : "Reload knowledge base"}
          >
            <RefreshCwIcon />
          </Button>
          <Button variant="ghost" size="sm" asChild>
            <a href={src} target="_blank" rel="noreferrer">
              <ExternalLinkIcon />
              <span className="hidden sm:inline">
                {zh ? "在新窗口打开" : "Open in new tab"}
              </span>
              <span className="sr-only sm:hidden">
                {zh ? "在新窗口打开" : "Open in new tab"}
              </span>
            </a>
          </Button>
        </div>
      </div>
      <iframe
        key={revision}
        title={zh ? "WeKnora 知识库管理" : "WeKnora knowledge base management"}
        src={src}
        className="block h-[calc(100dvh-13rem)] min-h-[28rem] w-full border-0"
        referrerPolicy="no-referrer"
        allow="clipboard-write"
      />
    </section>
  );
}

export function AssetCenter() {
  const { locale, t } = useI18n();
  const zh = locale.startsWith("zh");
  const { user } = useAuth();
  const status = useAssetStatus();
  return (
    <main className="mx-auto flex min-h-full w-full max-w-[1600px] flex-col gap-4 px-4 py-5 sm:px-7 sm:py-6">
      <header className="flex items-center gap-2">
        <WorkspaceSidebarTrigger className="md:hidden" />
        <h1 className="text-2xl font-semibold tracking-tight">
          {t.sidebar.assets}
        </h1>
      </header>
      {user && status.data ? (
        <Tabs defaultValue="weknora" className="gap-4">
          <TabsList className="w-fit">
            <TabsTrigger value="weknora" className="gap-2">
              <BookOpenIcon />
              WeKnora
            </TabsTrigger>
          </TabsList>
          <TabsContent value="weknora">
            <KnowledgeConsole
              key={user.id}
              status={status.data}
              viewer={user.id}
              zh={zh}
            />
          </TabsContent>
        </Tabs>
      ) : (
        <p className="text-muted-foreground text-sm">
          {user?.system_role === "admin" && status.isFetching
            ? zh
              ? "正在检查访问权限…"
              : "Checking access…"
            : zh
              ? "WeKnora 入口仅对已配置的管理员账号开放。"
              : "The WeKnora console is available to its configured administrator."}
        </p>
      )}
    </main>
  );
}
