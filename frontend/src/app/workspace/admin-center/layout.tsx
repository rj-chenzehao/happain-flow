"use client";

import Link from "next/link";
import { type ReactNode } from "react";

import { useThesisAccess } from "@/components/workspace/thesis-entry";
import { useI18n } from "@/core/i18n/hooks";

export default function AdminCenterLayout({
  children,
}: {
  children: ReactNode;
}) {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const { authorized, pending } = useThesisAccess();

  return (
    <main className="h-full overflow-y-auto p-6 sm:p-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <h1 className="text-2xl font-semibold">
          {zh ? "管理中心" : "Administration"}
        </h1>
        {pending && <p role="status">{zh ? "正在加载" : "Loading"}</p>}
        {!pending && !authorized && (
          <p role="alert">
            {zh
              ? "当前账号没有访问权限。"
              : "This account does not have access."}
          </p>
        )}
        {authorized && (
          <div className="grid gap-5 lg:grid-cols-[12rem_minmax(0,1fr)]">
            <nav
              aria-label={zh ? "管理菜单" : "Administration menu"}
              className="bg-card h-fit rounded-lg border p-2"
            >
              <Link
                href="/workspace/admin-center/thesis-templates"
                className="hover:bg-muted block rounded-md px-3 py-2 text-sm font-medium"
              >
                {zh ? "毕设模板" : "Thesis templates"}
              </Link>
            </nav>
            <div className="min-w-0">{children}</div>
          </div>
        )}
      </div>
    </main>
  );
}
