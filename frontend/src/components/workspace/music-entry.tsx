"use client";

import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import Link from "next/link";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { AssetPicker } from "@/components/workspace/assets/picker";
import { fetch } from "@/core/api/fetcher";
import { assetBusinessRequest } from "@/core/asset-business";
import { assetQueryKey, useAssetsStatus } from "@/core/assets";
import { useAuth } from "@/core/auth/AuthProvider";
import { getBackendBaseURL } from "@/core/config";
import { useI18n } from "@/core/i18n/hooks";

import { creatorAccessMessage } from "./creator-form";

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
      response.status === 403
        ? "assets_access_denied"
        : typeof body?.detail === "string"
          ? body.detail
          : "music_request_failed",
    );
  }
  return response.json() as Promise<T>;
}

export function MusicCreator({ inline = false }: { inline?: boolean }) {
  const { locale, t } = useI18n();
  const { user } = useAuth();
  const zh = locale === "zh-CN";
  const [title, setTitle] = useState("");
  const [style, setStyle] = useState("");
  const [file, setFile] = useState<File>();
  const assetStatus = useAssetsStatus();
  const [assetPickerOpen, setAssetPickerOpen] = useState(false);
  const [draft, setDraft] = useState<Draft>();
  const submitting = useRef(false);
  const access = useQuery({
    queryKey: ["music-creator", "status", user?.id],
    queryFn: ({ signal }) =>
      request<{ available: boolean }>("/status", { signal }),
    retry: false,
  });
  const available = access.data?.available === true;
  const analysis = useMutation({
    mutationFn: (audio: File | string) =>
      typeof audio === "string"
        ? request<Reference>("/analyze-asset/" + encodeURIComponent(audio), {
            method: "POST",
          })
        : request<Reference>("/analyze", { method: "POST", body: audio }),
  });
  const generation = useMutation({
    mutationFn: (body: Draft) =>
      request<{ clip_ids: string[] }>("/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    retry: false,
    onSettled: () => {
      submitting.current = false;
    },
  });
  const clips = useQueries({
    queries: (generation.data?.clip_ids ?? []).map((id) => ({
      queryKey: ["music-creator", "clip", user?.id, id],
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
  const error = generation.error ?? analysis.error;

  return (
    <div className="space-y-4">
      {!inline && (
        <h1 className="text-2xl font-semibold">
          {zh ? "音乐制作" : "Create music"}
        </h1>
      )}
      {!available && (
        <div className="flex flex-wrap items-center gap-2">
          <p role="status" className="text-muted-foreground text-sm">
            {creatorAccessMessage(t.creator, access.isPending, access.error)}
          </p>
          {!access.isPending && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={access.isFetching}
              onClick={() => void access.refetch()}
            >
              {t.creator.retry}
            </Button>
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="text-destructive text-sm">
          {error.message === "suno_connection_required" ? (
            <Link
              className="underline"
              href="/workspace/capabilities?tab=plugins#my-mcp-connections"
            >
              {zh ? "在能力中心连接 Suno" : "Connect Suno in Capability Center"}
            </Link>
          ) : zh ? (
            "操作失败，请检查参考音频或 Suno 连接后重试。"
          ) : (
            "Check the reference audio or Suno connection and try again."
          )}
        </p>
      )}
      <form
        className={inline ? "space-y-4" : "space-y-4 rounded-xl border p-4"}
        onSubmit={(event) => {
          event.preventDefault();
          if (
            !available ||
            !title.trim() ||
            !style.trim() ||
            submitting.current ||
            analysis.isPending
          )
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
          submitting.current = true;
          generation.mutate(next);
        }}
      >
        <label className="block space-y-2 text-sm">
          <span>{zh ? "参考音频" : "Reference audio"}</span>
          <Input
            type="file"
            accept="audio/*,.flac,.m4a"
            disabled={!available || analysis.isPending || generation.isPending}
            onChange={(event) => {
              setFile(event.currentTarget.files?.[0]);
              analysis.reset();
            }}
          />
        </label>
        <Button
          type="button"
          variant="outline"
          disabled={
            !available || !file || analysis.isPending || generation.isPending
          }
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
        {assetStatus.data?.available && (
          <Button
            type="button"
            variant="outline"
            disabled={!available || analysis.isPending || generation.isPending}
            onClick={() => setAssetPickerOpen(true)}
          >
            {zh
              ? "从素材库选择参考音频"
              : "Choose reference audio from asset library"}
          </Button>
        )}
        <AssetPicker
          open={assetPickerOpen}
          onOpenChange={setAssetPickerOpen}
          kind="audio"
          onSelect={(asset) => {
            setFile(undefined);
            analysis.mutate(asset.id);
          }}
        />
        {analysis.data && (
          <p role="status" className="text-muted-foreground text-sm">
            {analysis.data.bpm
              ? "+- " + Math.round(analysis.data.bpm) + " BPM · "
              : ""}
            {Math.round(analysis.data.duration)} s
          </p>
        )}
        <label className="block space-y-2 text-sm">
          <span>{t.creator.musicTitle}</span>
          <Input
            required
            maxLength={256}
            value={title}
            onChange={(event) => setTitle(event.currentTarget.value)}
          />
        </label>
        <label className="block space-y-2 text-sm">
          <span>{t.creator.musicStyle}</span>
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
            !available ||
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
      {clips.map((clipQuery, index) => (
        <section
          className="flex items-center justify-between gap-3 rounded-xl border p-4"
          key={generation.data?.clip_ids[index]}
        >
          <h2 className="font-medium">
            {clipQuery.data?.title ?? (zh ? "版本 " : "Version ") + (index + 1)}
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
          {assetStatus.data?.available &&
            clipQuery.data?.status === "complete" && (
              <SaveClipButton
                key={clipQuery.data.id}
                id={clipQuery.data.id}
                zh={zh}
              />
            )}
        </section>
      ))}
    </div>
  );
}

function SaveClipButton({ id, zh }: { id: string; zh: boolean }) {
  const { user } = useAuth();
  const client = useQueryClient();
  const [needsCredit, setNeedsCredit] = useState(false);
  const [status, setStatus] = useState<string>();
  const save = useMutation({
    mutationFn: (confirm: boolean) =>
      assetBusinessRequest<{ status: string }>(
        "/api/music-creator/clips/" +
          encodeURIComponent(id) +
          "/save-to-assets",
        { confirm },
      ),
    retry: false,
    onSuccess: async (result) => {
      setNeedsCredit(result.status === "requires_credit");
      setStatus(result.status);
      if (result.status === "saved")
        await client.invalidateQueries({ queryKey: assetQueryKey(user?.id) });
    },
  });
  return (
    <div className="space-y-2">
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={save.isPending || status === "saved"}
        onClick={() => {
          setNeedsCredit(false);
          save.mutate(false);
        }}
      >
        {status === "saved"
          ? zh
            ? "已保存"
            : "Saved"
          : zh
            ? "保存到素材库"
            : "Save to asset library"}
      </Button>
      {needsCredit && (
        <div className="space-y-1 text-sm">
          <p>
            {zh
              ? "下载此曲目需要消耗一个 Suno 下载额度。"
              : "Downloading this track uses one Suno download credit."}
          </p>
          <Button
            type="button"
            size="sm"
            disabled={save.isPending}
            onClick={() => {
              setNeedsCredit(false);
              save.mutate(true);
            }}
          >
            {zh ? "确认消耗额度并保存" : "Use a credit and save"}
          </Button>
        </div>
      )}
      {status === "processing" && !save.isPending && (
        <p role="status" className="text-sm">
          {zh
            ? "Suno 正在准备音频，请稍后重试。"
            : "Suno is preparing your audio. Try again shortly."}
        </p>
      )}
      {save.isError && (
        <p role="alert" className="text-destructive text-sm">
          {zh
            ? "保存失败，请稍后重试。"
            : "Could not save the track. Try again shortly."}
        </p>
      )}
    </div>
  );
}
