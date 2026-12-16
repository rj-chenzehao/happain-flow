"use client";

import { useMutation, useQueries, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import { useI18n } from "@/core/i18n/hooks";

type Clip = {
  id: string;
  title: string;
  status: string;
  song_url: string | null;
};
type Reference = { bpm: number | null; duration: number; confidence: number };
type Draft = { title: string; description: string; request_id: string };

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(
    getBackendBaseURL() + "/api/music-creator" + path,
    options,
  );
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as {
      detail?: unknown;
    } | null;
    throw new Error(
      typeof body?.detail === "string" ? body.detail : "music_request_failed",
    );
  }
  return response.json() as Promise<T>;
}

export default function MusicCreatorPage() {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const [title, setTitle] = useState("");
  const [style, setStyle] = useState("");
  const [file, setFile] = useState<File>();
  const [draft, setDraft] = useState<Draft>();
  const access = useQuery({
    queryKey: ["music-creator", "status"],
    queryFn: () => request("/status"),
    retry: false,
  });
  const analysis = useMutation({
    mutationFn: (audio: File) =>
      request<Reference>("/analyze", { method: "POST", body: audio }),
  });
  const generation = useMutation({
    mutationFn: (body: Draft) =>
      request<{ clip_ids: string[] }>("/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
  });
  const clips = useQueries({
    queries: (generation.data?.clip_ids ?? []).map((id) => ({
      queryKey: ["music-creator", "clip", id],
      queryFn: () => request<Clip>("/clips/" + encodeURIComponent(id)),
      refetchInterval: (query: {
        state: { data?: Clip; error: Error | null };
      }) =>
        query.state.error ||
        ["complete", "error", "failed"].includes(query.state.data?.status ?? "")
          ? false
          : 5000,
      retry: false,
    })),
  });
  const error = generation.error ?? analysis.error ?? access.error;

  return (
    <main className="h-full overflow-y-auto p-6 sm:p-8">
      <div className="mx-auto max-w-3xl space-y-5">
        <h1 className="text-2xl font-semibold">
          {zh ? "音乐制作" : "Create music"}
        </h1>
        {error && (
          <p role="alert" className="text-destructive text-sm">
            {error.message === "suno_connection_required" ? (
              <Link
                className="underline"
                href="/workspace/capabilities?tab=plugins#my-mcp-connections"
              >
                {zh
                  ? "在能力中心连接 Suno"
                  : "Connect Suno in Capability Center"}
              </Link>
            ) : zh ? (
              "操作失败，请检查参考音频或 Suno 连接后重试。"
            ) : (
              "Check the reference audio or Suno connection and try again."
            )}
          </p>
        )}
        {access.isSuccess && (
          <form
            className="space-y-4 rounded-xl border p-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (!title.trim() || !style.trim() || generation.isPending)
                return;
              const tempo = analysis.data?.bpm;
              const description =
                (tempo
                  ? (zh ? "参考速度约 " : "Reference tempo about ") +
                    Math.round(tempo) +
                    " BPM. "
                  : "") + style.trim();
              const titleValue = title.trim();
              const next =
                generation.isError &&
                draft?.title === titleValue &&
                draft.description === description
                  ? draft
                  : {
                      title: titleValue,
                      description,
                      request_id: crypto.randomUUID(),
                    };
              setDraft(next);
              generation.mutate(next);
            }}
          >
            <label className="block space-y-2 text-sm">
              <span>{zh ? "参考音频" : "Reference audio"}</span>
              <Input
                type="file"
                accept="audio/*,.flac,.m4a"
                disabled={analysis.isPending || generation.isPending}
                onChange={(event) => {
                  setFile(event.currentTarget.files?.[0]);
                  analysis.reset();
                }}
              />
            </label>
            <Button
              type="button"
              variant="outline"
              disabled={!file || analysis.isPending || generation.isPending}
              onClick={() => {
                if (file) analysis.mutate(file);
              }}
            >
              {analysis.isPending
                ? zh
                  ? "分析中…"
                  : "Analyzing…"
                : zh
                  ? "分析节奏"
                  : "Analyze tempo"}
            </Button>
            {analysis.data && (
              <p role="status" className="text-muted-foreground text-sm">
                {analysis.data.bpm
                  ? "+- " + Math.round(analysis.data.bpm) + " BPM · "
                  : ""}
                {Math.round(analysis.data.duration)} s
              </p>
            )}
            <label className="block space-y-2 text-sm">
              <span>{zh ? "曲名" : "Title"}</span>
              <Input
                required
                maxLength={256}
                value={title}
                onChange={(event) => setTitle(event.currentTarget.value)}
              />
            </label>
            <label className="block space-y-2 text-sm">
              <span>{zh ? "音乐风格" : "Music style"}</span>
              <Textarea
                required
                maxLength={2900}
                value={style}
                onChange={(event) => setStyle(event.currentTarget.value)}
              />
            </label>
            <Button
              type="submit"
              disabled={
                generation.isPending ||
                analysis.isPending ||
                !title.trim() ||
                !style.trim()
              }
            >
              {generation.isPending
                ? zh
                  ? "提交中…"
                  : "Submitting…"
                : zh
                  ? "用 Suno 生成纯音乐"
                  : "Generate instrumental music with Suno"}
            </Button>
          </form>
        )}
        {clips.map((clipQuery, index) => (
          <section
            className="flex items-center justify-between gap-3 rounded-xl border p-4"
            key={generation.data?.clip_ids[index]}
          >
            <h2 className="font-medium">
              {clipQuery.data?.title ??
                (zh ? "版本 " : "Version ") + (index + 1)}
            </h2>
            {clipQuery.data?.song_url &&
            ["streaming", "complete"].includes(clipQuery.data.status) ? (
              <a
                className="text-sm underline"
                href={clipQuery.data.song_url}
                target="_blank"
                rel="noreferrer"
              >
                {zh ? "在 Suno 试听和下载" : "Listen and download on Suno"}
              </a>
            ) : clipQuery.isError ||
              ["error", "failed"].includes(clipQuery.data?.status ?? "") ? (
              <p role="alert" className="text-destructive text-sm">
                {zh ? "曲目暂不可用" : "Track unavailable"}
              </p>
            ) : (
              <p role="status" className="text-muted-foreground text-sm">
                {zh ? "生成中…" : "Generating…"}
              </p>
            )}
          </section>
        ))}
      </div>
    </main>
  );
}
