"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

import {
  weknoraError,
  weknoraRequest,
  weknoraSettingsKey,
  type Kind,
  type Preset,
  type WeKnoraSettings,
} from "./weknora-settings-api";

export function WeKnoraModelPanel({ kind }: { kind: Kind }) {
  const { user } = useAuth();
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const queryKey = weknoraSettingsKey(user?.id);
  const settings = useQuery({
    queryKey,
    queryFn: ({ signal }) =>
      weknoraRequest<WeKnoraSettings>("", "GET", undefined, signal),
    retry: false,
  });
  if (settings.isPending)
    return <p role="status">{zh ? "正在加载…" : "Loading…"}</p>;
  if (!settings.data)
    return <p role="alert">{weknoraError(settings.error, zh)}</p>;
  if (!settings.data.connection)
    return (
      <p>
        {zh
          ? "请先在「设置 → 知识库」配置 WeKnora 连接。"
          : "Configure the WeKnora connection under Settings → Knowledge first."}
      </p>
    );
  return (
    <ModelForm
      key={kind}
      kind={kind}
      zh={zh}
      settings={settings.data}
      userId={user?.id}
    />
  );
}

function ModelForm({
  kind,
  zh,
  settings,
  userId,
}: {
  kind: Kind;
  zh: boolean;
  settings: WeKnoraSettings;
  userId?: string;
}) {
  const query = useQueryClient();
  const presets = settings.presets[kind];
  const [preset, setPreset] = useState<Preset>(presets[0]!);
  const [url, setUrl] = useState(preset.base_url);
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  const [pending, setPending] = useState(false);
  const [status, setStatus] = useState<{ text: string; error?: boolean }>();
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function submit(test: boolean) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setPending(true);
    setStatus(undefined);
    try {
      const result = await weknoraRequest<{ dimension: number | null }>(
        test ? "/models/test" : "/models",
        "POST",
        {
          kind,
          provider: preset.id,
          model: model.trim(),
          base_url: url.trim() || undefined,
          api_key: key.trim(),
        },
        controller.signal,
      );
      if (!test)
        await query.invalidateQueries({ queryKey: weknoraSettingsKey(userId) });
      if (controller.signal.aborted) return;
      if (!test) setKey("");
      const success = test
        ? zh
          ? "测试通过"
          : "Test passed"
        : zh
          ? "已同步到 WeKnora"
          : "Synchronized to WeKnora";
      setStatus({
        text: result.dimension
          ? success + " · " + result.dimension + (zh ? " 维" : " dimensions")
          : success,
      });
    } catch (error) {
      if (!controller.signal.aborted)
        setStatus({ text: weknoraError(error, zh), error: true });
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }

  return (
    <div className="space-y-4">
      <ul className="space-y-2 text-sm">
        {settings.models
          .filter((row) => row.kind === kind)
          .map((row) => (
            <li key={row.id} className="rounded-md border px-3 py-2">
              <span className="font-medium">{row.model}</span> ·{" "}
              {presets.find((item) => item.id === row.provider)?.label ??
                row.provider}
              {row.dimension && (
                <span className="text-muted-foreground">
                  {" "}
                  · {row.dimension}
                  {zh ? " 维" : " dimensions"}
                </span>
              )}
            </li>
          ))}
      </ul>
      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          void submit(false);
        }}
      >
        <fieldset disabled={pending} className="grid gap-3 sm:grid-cols-2">
          <label className="grid gap-1 text-sm">
            {zh ? "供应商" : "Provider"}
            <select
              className="bg-background h-9 rounded-md border px-2"
              value={preset.id}
              onChange={(event) => {
                const next = presets.find(
                  (item) => item.id === event.target.value,
                )!;
                setPreset(next);
                setUrl(next.base_url);
                setKey("");
                setStatus(undefined);
              }}
            >
              {presets.map((item) => (
                <option value={item.id} key={item.id}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label className="grid gap-1 text-sm">
            {zh ? "模型 ID" : "Model ID"}
            <Input
              required
              value={model}
              onChange={(event) => {
                setModel(event.target.value);
                setStatus(undefined);
              }}
            />
          </label>
          <label className="grid gap-1 text-sm">
            Base URL
            <Input
              required
              type="url"
              value={url}
              onChange={(event) => {
                setUrl(event.target.value);
                setKey("");
                setStatus(undefined);
              }}
            />
          </label>
          <label className="grid gap-1 text-sm">
            API Key
            <Input
              required
              type="password"
              autoComplete="new-password"
              value={key}
              onChange={(event) => {
                setKey(event.target.value);
                setStatus(undefined);
              }}
            />
          </label>
        </fieldset>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            disabled={pending || !model.trim() || !url.trim() || !key.trim()}
            onClick={() => void submit(true)}
          >
            {zh ? "测试模型" : "Test model"}
          </Button>
          <Button type="submit" disabled={pending}>
            {zh ? "保存并同步" : "Save and sync"}
          </Button>
        </div>
        {pending && (
          <p role="status">{zh ? "正在验证模型…" : "Verifying model…"}</p>
        )}
        {status && (
          <p
            role={status.error ? "alert" : "status"}
            className={
              status.error
                ? "text-destructive text-sm"
                : "text-muted-foreground text-sm"
            }
          >
            {status.text}
          </p>
        )}
      </form>
    </div>
  );
}
