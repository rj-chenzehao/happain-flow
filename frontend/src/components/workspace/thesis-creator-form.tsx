"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useI18n } from "@/core/i18n/hooks";
import {
  formText,
  thesisError,
  thesisJson,
  thesisRequest,
  type ThesisProject,
} from "@/core/thesis-creator";

import { creatorAccessMessage } from "./creator-form";
import { useThesisAccess } from "./thesis-entry";

export function ThesisCreatorForm({ inline = false }: { inline?: boolean }) {
  const { locale, t } = useI18n();
  const zh = locale === "zh-CN";
  const {
    authorized,
    available,
    pending,
    userId,
    error: accessError,
    refresh,
    refreshing,
  } = useThesisAccess();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const request = useRef<{ fingerprint: string; id: string } | null>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), [userId]);

  const templates = useQuery({
    queryKey: ["thesis", "templates", userId],
    enabled: authorized,
    retry: false,
    queryFn: ({ signal }) =>
      thesisRequest<{ items: { id: string; name: string }[] }>(
        "/templates",
        userId,
        { signal },
      ),
  });
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (controller.current || !available || !templates.data?.items.length)
      return;
    const form = new FormData(event.currentTarget);
    const data = {
      title: formText(form, "title"),
      description: formText(form, "description"),
      repository_path: formText(form, "repository_path"),
      template_id: formText(form, "template_id"),
    };
    const fingerprint = JSON.stringify(data);
    if (request.current?.fingerprint !== fingerprint) {
      request.current = { fingerprint, id: crypto.randomUUID() };
    }
    const operation = new AbortController();
    controller.current = operation;
    setBusy(true);
    setError(undefined);
    try {
      const project = await thesisRequest<ThesisProject>("/projects", userId, {
        ...thesisJson({ ...data, request_id: request.current.id }),
        signal: operation.signal,
      });
      if (!operation.signal.aborted)
        router.push("/workspace/thesis-creator/" + project.id);
    } catch (cause) {
      if (!operation.signal.aborted) setError(cause);
    } finally {
      controller.current = null;
      if (!operation.signal.aborted) setBusy(false);
    }
  }

  return (
    <form
      onSubmit={submit}
      className={
        inline ? "space-y-4" : "bg-card space-y-4 rounded-xl border p-5"
      }
    >
      {!inline && (
        <h2 className="text-lg font-semibold">
          {zh ? "新建项目" : "New project"}
        </h2>
      )}
      <label className="block space-y-2 text-sm">
        <span>{zh ? "脚手架模板" : "Scaffold template"}</span>
        <select
          name="template_id"
          required
          defaultValue=""
          className="border-input bg-background block h-9 w-full rounded-md border px-3"
        >
          <option value="" disabled>
            {zh ? "选择模板" : "Select a template"}
          </option>
          {templates.data?.items.map((template) => (
            <option key={template.id} value={template.id}>
              {template.name}
            </option>
          ))}
        </select>
      </label>
      <label className="block space-y-2 text-sm">
        <span>{zh ? "毕设题目" : "Project title"}</span>
        <Input name="title" maxLength={160} required />
      </label>
      <label className="block space-y-2 text-sm">
        <span>{zh ? "基本描述" : "Project description"}</span>
        <Textarea name="description" maxLength={8000} rows={5} required />
      </label>
      <label className="block space-y-2 text-sm">
        <span>{zh ? "正式仓库路径" : "Destination repository path"}</span>
        <Input
          name="repository_path"
          placeholder="llm-library-system"
          pattern={"[a-z0-9][a-z0-9_\\-]{0,63}"}
          maxLength={64}
          required
        />
      </label>
      {templates.isError && (
        <p role="alert" className="text-destructive text-sm">
          {thesisError(templates.error, zh)}
        </p>
      )}
      {!available && (
        <div className="flex flex-wrap items-center gap-2">
          <p role="status" className="text-muted-foreground text-sm">
            {creatorAccessMessage(
              t.creator,
              pending,
              accessError,
              t.creator.thesisUnavailable,
            )}
          </p>
          {!pending && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={refreshing}
              onClick={() => void refresh()}
            >
              {t.creator.retry}
            </Button>
          )}
        </div>
      )}
      {available && templates.data?.items.length === 0 && (
        <Link
          className="text-sm underline"
          href="/workspace/admin-center/thesis-templates"
        >
          {zh ? "前往管理中心启用模板" : "Enable a template in Administration"}
        </Link>
      )}
      {error != null && (
        <p role="alert" className="text-destructive text-sm">
          {thesisError(error, zh)}
        </p>
      )}
      {inline && authorized && (
        <Link
          href="/workspace/thesis-creator"
          className="text-muted-foreground mr-3 text-sm hover:underline"
        >
          {zh ? "项目记录" : "Projects"}
        </Link>
      )}
      <Button
        type="submit"
        disabled={busy || !available || !templates.data?.items.length}
      >
        {busy
          ? zh
            ? "正在创建"
            : "Creating"
          : zh
            ? "开始分析"
            : "Start analysis"}
      </Button>
    </form>
  );
}
