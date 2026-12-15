"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { isStaticWebsiteOnly } from "@/core/static-mode";

import { SettingsSection } from "./settings-section";
import {
  weknoraError,
  weknoraRequest,
  weknoraSettingsKey,
  type RetrievalModel,
  type WeKnoraBase,
  type WeKnoraSettings,
} from "./weknora-settings-api";

const selectClass = "bg-background h-9 min-w-0 rounded-md border px-2";

function useAction(zh: boolean) {
  const active = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error?: boolean }>();
  useEffect(() => () => active.current?.abort(), []);
  async function run(
    task: (signal: AbortSignal) => Promise<void>,
    success?: string,
  ) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setMessage(undefined);
    try {
      await task(controller.signal);
      if (!controller.signal.aborted && success) setMessage({ text: success });
    } catch (error) {
      if (!controller.signal.aborted)
        setMessage({ text: weknoraError(error, zh), error: true });
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return {
    busy,
    run,
    feedback: busy ? (
      <p role="status">{zh ? "处理中…" : "Working…"}</p>
    ) : (
      message && (
        <p
          role={message.error ? "alert" : "status"}
          className={
            message.error ? "text-destructive" : "text-muted-foreground"
          }
        >
          {message.text}
        </p>
      )
    ),
  };
}

export function WeKnoraSettingsPage() {
  const { user } = useAuth();
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const allowed = user?.system_role === "admin" && !isStaticWebsiteOnly();
  const queryClient = useQueryClient();
  const key = weknoraSettingsKey(user?.id);
  const settings = useQuery({
    queryKey: key,
    queryFn: ({ signal }) =>
      weknoraRequest<WeKnoraSettings>("", "GET", undefined, signal),
    enabled: allowed,
    retry: false,
  });
  const basesKey = [
    "weknora-bases",
    user?.id,
    settings.data?.connection?.base_url,
    settings.data?.connection?.tenant_id,
  ];
  const connection = settings.data?.connection;
  const bases = useQuery({
    queryKey: basesKey,
    queryFn: ({ signal }) =>
      weknoraRequest<{ bases: WeKnoraBase[] }>(
        "/bases",
        "GET",
        undefined,
        signal,
      ),
    enabled: allowed && !!connection,
    retry: false,
  });
  if (!allowed) return null;
  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: key }),
      queryClient.invalidateQueries({ queryKey: ["weknora-bases", user?.id] }),
    ]);
  };
  return (
    <SettingsSection
      title="WeKnora"
      description={
        zh
          ? "配置知识库连接和新库默认模型。"
          : "Configure the knowledge connection and model defaults for new bases."
      }
    >
      {settings.isPending && (
        <p role="status">{zh ? "正在加载…" : "Loading…"}</p>
      )}
      {settings.error && (
        <p role="alert" className="text-destructive">
          {weknoraError(settings.error, zh)}
        </p>
      )}
      {settings.data && (
        <div className="space-y-6 text-sm">
          <ConnectionForm
            key={(connection?.base_url ?? "") + (connection?.tenant_id ?? "")}
            current={connection ?? null}
            zh={zh}
            refresh={refresh}
          />
          {connection && (
            <>
              <DefaultsForm
                key={JSON.stringify(settings.data.defaults)}
                settings={settings.data}
                zh={zh}
                refresh={refresh}
              />
              <CreateBase
                zh={zh}
                enabled={!!settings.data.defaults}
                models={settings.data.models}
                refresh={refresh}
              />
              {bases.error && (
                <p role="alert" className="text-destructive">
                  {weknoraError(bases.error, zh)}
                </p>
              )}
              {bases.data?.bases.map((base) => (
                <BaseCard
                  key={
                    base.id +
                    (base.rerank ?? "") +
                    (base.embedding ?? "") +
                    String(base.shared)
                  }
                  base={base}
                  models={settings.data.models}
                  zh={zh}
                  refresh={refresh}
                />
              ))}
            </>
          )}
        </div>
      )}
    </SettingsSection>
  );
}

function ConnectionForm({
  current,
  zh,
  refresh,
}: {
  current: WeKnoraSettings["connection"];
  zh: boolean;
  refresh: () => Promise<void>;
}) {
  const [url, setUrl] = useState(current?.base_url ?? "");
  const [tenant, setTenant] = useState(current?.tenant_id ?? "");
  const [retrieve, setRetrieve] = useState("");
  const [manage, setManage] = useState("");
  const { run, busy, feedback } = useAction(zh);
  const sameTarget =
    current !== null &&
    url.trim().replace(/\/+$/, "") === current.base_url &&
    tenant.trim() === current.tenant_id;
  function submit(test: boolean) {
    void run(
      async (signal) => {
        await weknoraRequest(
          test ? "/connection/test" : "/connection",
          test ? "POST" : "PUT",
          {
            base_url: url.trim(),
            tenant_id: tenant.trim(),
            retrieve_key: retrieve.trim() || undefined,
            manage_key: manage.trim() || undefined,
          },
          signal,
        );
        if (!test && !signal.aborted) {
          setRetrieve("");
          setManage("");
          await refresh();
        }
      },
      test
        ? zh
          ? "连接与权限验证通过"
          : "Connection and permissions verified"
        : zh
          ? "连接已生效"
          : "Connection activated",
    );
  }
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit(false);
      }}
    >
      <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1">
          {zh ? "服务地址" : "Service URL"}
          <Input
            required
            type="url"
            value={url}
            onChange={(event) => {
              setUrl(event.target.value);
              setRetrieve("");
              setManage("");
            }}
          />
        </label>
        <label className="grid gap-1">
          {zh ? "租户 ID" : "Tenant ID"}
          <Input
            required
            inputMode="numeric"
            pattern="[1-9][0-9]{0,19}"
            value={tenant}
            onChange={(event) => {
              setTenant(event.target.value);
              setRetrieve("");
              setManage("");
            }}
          />
        </label>
        <label className="grid gap-1">
          {zh ? "检索 Key" : "Retrieval key"}
          <Input
            required={!sameTarget}
            type="password"
            autoComplete="new-password"
            value={retrieve}
            placeholder={
              sameTarget
                ? zh
                  ? "已配置，留空保留"
                  : "Configured. Leave blank to keep"
                : undefined
            }
            onChange={(event) => setRetrieve(event.target.value)}
          />
        </label>
        <label className="grid gap-1">
          {zh ? "管理 Key" : "Management key"}
          <Input
            required={!sameTarget}
            type="password"
            autoComplete="new-password"
            value={manage}
            placeholder={
              sameTarget
                ? zh
                  ? "已配置，留空保留"
                  : "Configured. Leave blank to keep"
                : undefined
            }
            onChange={(event) => setManage(event.target.value)}
          />
        </label>
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="outline"
          disabled={
            busy || !url || !tenant || (!sameTarget && (!retrieve || !manage))
          }
          onClick={() => submit(true)}
        >
          {zh ? "测试连接" : "Test connection"}
        </Button>
        <Button type="submit" disabled={busy}>
          {zh ? "保存连接" : "Save connection"}
        </Button>
      </div>
      {feedback}
    </form>
  );
}

function ModelOptions({ models }: { models: RetrievalModel[] }) {
  return (
    <>
      {models.map((item) => (
        <option key={item.id} value={item.id}>
          {item.model} · {item.provider}
          {item.dimension ? " · " + item.dimension : ""}
        </option>
      ))}
    </>
  );
}

function DefaultsForm({
  settings,
  zh,
  refresh,
}: {
  settings: WeKnoraSettings;
  zh: boolean;
  refresh: () => Promise<void>;
}) {
  const [embedding, setEmbedding] = useState(
    settings.defaults?.embedding ?? "",
  );
  const [rerank, setRerank] = useState(settings.defaults?.rerank ?? "");
  const { run, busy, feedback } = useAction(zh);
  return (
    <form
      className="space-y-3 border-t pt-4"
      onSubmit={(event) => {
        event.preventDefault();
        void run(
          async (signal) => {
            await weknoraRequest(
              "/defaults",
              "PUT",
              { embedding, rerank },
              signal,
            );
            await refresh();
          },
          zh ? "默认模型已生效" : "Defaults activated",
        );
      }}
    >
      <h3 className="font-medium">
        {zh ? "新库默认模型" : "Defaults for new bases"}
      </h3>
      {!settings.models.length && (
        <p className="text-muted-foreground">
          {zh
            ? "先在「设置 → 模型」添加向量模型和重排模型。"
            : "Add embedding and rerank models under Settings → Models."}
        </p>
      )}
      <fieldset className="grid gap-3 sm:grid-cols-2" disabled={busy}>
        <label className="grid gap-1">
          {zh ? "向量模型" : "Embedding model"}
          <select
            required
            className={selectClass}
            value={embedding}
            onChange={(event) => setEmbedding(event.target.value)}
          >
            <option value="" />
            <ModelOptions
              models={settings.models.filter(
                (item) => item.kind === "embedding",
              )}
            />
          </select>
        </label>
        <label className="grid gap-1">
          {zh ? "重排模型" : "Rerank model"}
          <select
            required
            className={selectClass}
            value={rerank}
            onChange={(event) => setRerank(event.target.value)}
          >
            <option value="" />
            <ModelOptions
              models={settings.models.filter((item) => item.kind === "rerank")}
            />
          </select>
        </label>
      </fieldset>
      <Button type="submit" disabled={busy || !embedding || !rerank}>
        {zh ? "保存默认模型" : "Save defaults"}
      </Button>
      {feedback}
    </form>
  );
}

function CreateBase({
  zh,
  enabled,
  models,
  refresh,
}: {
  zh: boolean;
  enabled: boolean;
  models: RetrievalModel[];
  refresh: () => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [embedding, setEmbedding] = useState("");
  const identity = useRef<string | null>(null);
  const { run, busy, feedback } = useAction(zh);
  return (
    <form
      className="space-y-2 border-t pt-4"
      onSubmit={(event) => {
        event.preventDefault();
        void run(
          async (signal) => {
            identity.current ??= uuid();
            await weknoraRequest(
              "/bases",
              "POST",
              {
                name: name.trim(),
                request_id: identity.current,
                embedding: embedding || undefined,
              },
              signal,
            );
            if (!signal.aborted) {
              identity.current = null;
              setName("");
              await refresh();
            }
          },
          zh ? "知识库已创建" : "Knowledge base created",
        );
      }}
    >
      <label className="grid gap-1">
        {zh ? "新知识库名称" : "New knowledge base name"}
        <Input
          required
          maxLength={100}
          value={name}
          disabled={busy}
          onChange={(event) => {
            identity.current = null;
            setName(event.target.value);
          }}
        />
      </label>
      <label className="grid gap-1">
        {zh ? "向量模型" : "Embedding model"}
        <select
          className={selectClass}
          value={embedding}
          disabled={busy}
          onChange={(event) => {
            identity.current = null;
            setEmbedding(event.target.value);
          }}
        >
          <option value="">{zh ? "使用默认模型" : "Use default model"}</option>
          <ModelOptions
            models={models.filter((item) => item.kind === "embedding")}
          />
        </select>
      </label>
      <Button type="submit" disabled={busy || !enabled || !name.trim()}>
        {zh ? "创建知识库" : "Create knowledge base"}
      </Button>
      {feedback}
    </form>
  );
}

function uuid() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6]! & 0x0f) | 0x40;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20),
  ].join("-");
}

function BaseCard({
  base,
  models,
  zh,
  refresh,
}: {
  base: WeKnoraBase;
  models: RetrievalModel[];
  zh: boolean;
  refresh: () => Promise<void>;
}) {
  const [rerank, setRerank] = useState(base.rerank ?? "");
  const [embedding, setEmbedding] = useState("");
  const [shared, setShared] = useState(base.shared);
  const { busy, run, feedback } = useAction(zh);
  function apply(binding: Record<string, string | boolean | null>) {
    void run(
      async (signal) => {
        await weknoraRequest(
          "/bases/" + encodeURIComponent(base.id) + "/models",
          "PUT",
          binding,
          signal,
        );
        await refresh();
      },
      zh ? "绑定已更新" : "Binding updated",
    );
  }
  return (
    <details className="rounded-md border px-3 py-2">
      <summary className="cursor-pointer font-medium">{base.name}</summary>
      <div className="mt-3 space-y-3">
        <form
          className="grid gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            apply({ rerank: rerank || null, shared });
          }}
        >
          <label className="grid gap-1">
            {zh ? "重排模型" : "Rerank model"}
            <select
              className={selectClass}
              value={rerank}
              disabled={busy}
              onChange={(event) => setRerank(event.target.value)}
            >
              <option value="">
                {zh ? "仅混合召回" : "Hybrid recall only"}
              </option>
              <ModelOptions
                models={models.filter((item) => item.kind === "rerank")}
              />
            </select>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={shared}
              disabled={busy}
              onChange={(event) => setShared(event.target.checked)}
            />
            {zh
              ? "共享给已登录的 Happain Flow 用户"
              : "Share with signed-in Happain Flow users"}
          </label>
          <Button
            type="submit"
            variant="outline"
            className="justify-self-start"
            disabled={busy}
          >
            {zh ? "保存检索设置" : "Save retrieval settings"}
          </Button>
        </form>
        <form
          className="grid gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (embedding) apply({ embedding });
          }}
        >
          <label className="grid gap-1">
            {zh
              ? "替换向量模型（仅空库）"
              : "Replace embedding model (empty bases only)"}
            <select
              className={selectClass}
              value={embedding}
              disabled={busy}
              onChange={(event) => setEmbedding(event.target.value)}
            >
              <option value="" />
              <ModelOptions
                models={models.filter((item) => item.kind === "embedding")}
              />
            </select>
          </label>
          <Button
            type="submit"
            variant="outline"
            className="justify-self-start"
            disabled={busy || !embedding}
          >
            {zh ? "切换向量模型" : "Switch embedding model"}
          </Button>
        </form>
        {feedback}
        <DocumentForm base={base.id} zh={zh} />
      </div>
    </details>
  );
}

function DocumentForm({ base, zh }: { base: string; zh: boolean }) {
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [receipt, setReceipt] = useState<{
    id: string;
    parse_status: string | null;
  }>();
  const { busy, run, feedback } = useAction(zh);
  const path = "/bases/" + encodeURIComponent(base) + "/documents";
  return (
    <form
      className="space-y-2 border-t pt-3"
      onSubmit={(event) => {
        event.preventDefault();
        void run(
          async (signal) => {
            const result = await weknoraRequest<{
              id: string;
              parse_status: string | null;
            }>(path, "POST", { title, content }, signal);
            if (!signal.aborted) {
              setReceipt(result);
              setTitle("");
              setContent("");
            }
          },
          zh ? "文档已提交索引" : "Document submitted for indexing",
        );
      }}
    >
      <label className="grid gap-1">
        {zh ? "文档标题" : "Document title"}
        <Input
          required
          value={title}
          disabled={busy}
          onChange={(event) => setTitle(event.target.value)}
        />
      </label>
      <label className="grid gap-1">
        {zh ? "文档内容" : "Document content"}
        <Textarea
          required
          value={content}
          disabled={busy}
          onChange={(event) => setContent(event.target.value)}
        />
      </label>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="outline" disabled={busy}>
          {zh ? "导入文档" : "Import document"}
        </Button>
        {receipt && (
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                const result = await weknoraRequest<typeof receipt>(
                  path + "/" + encodeURIComponent(receipt.id),
                  "GET",
                  undefined,
                  signal,
                );
                if (!signal.aborted) setReceipt(result);
              })
            }
          >
            {zh ? "刷新索引状态" : "Refresh indexing status"}
          </Button>
        )}
      </div>
      {receipt && (
        <p role="status">
          {zh ? "索引状态" : "Index status"} ·{" "}
          {receipt.parse_status ?? (zh ? "待处理" : "Pending")}
        </p>
      )}
      {feedback}
    </form>
  );
}
