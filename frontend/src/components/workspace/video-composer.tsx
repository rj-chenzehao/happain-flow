"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Music2Icon, UploadIcon, VideoIcon, XIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Suggestion } from "@/components/ai-elements/suggestion";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { getSessionComposerDraftStorage } from "@/core/threads/composer-draft";
import {
  videoError,
  videoJson,
  videoRequest,
  videoUrl,
  type Music,
} from "@/core/video-creator";
import { cn } from "@/lib/utils";

type Field = "theme" | "bgm" | "seconds" | "request";

function videoModeLabel(zh: boolean) {
  return zh ? "视频制作" : "Create video";
}

export function useVideoComposer(threadId: string | undefined) {
  const { user } = useAuth();
  const router = useRouter();
  const client = useQueryClient();
  const status = useQuery({
    queryKey: ["video-creator", "status", user?.id],
    enabled: user?.system_role === "admin",
    retry: false,
    staleTime: 60_000,
    queryFn: async ({ signal }) => {
      try {
        return await videoRequest<{ available: boolean }>("/status", { signal });
      } catch (error) {
        // This response is returned only after the Gateway's video owner check.
        if (
          error instanceof Error &&
          error.message === "video_service_unavailable"
        ) {
          return { available: false };
        }
        throw error;
      }
    },
  });
  const canAccess = user?.system_role === "admin" && status.isSuccess;
  const available = canAccess && status.data?.available === true;
  const [active, setActive] = useState(false);
  const [bgm, setBgm] = useState("");
  const [seconds, setSeconds] = useState("75");
  const [ratio, setRatio] = useState("9:16");
  const [custom, setCustom] = useState(false);
  const [pending, setPending] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<{ field: Field; cause: unknown }>();
  const [hydrated, setHydrated] = useState<string>();
  const inFlight = useRef(false);
  const request = useRef<{ key: string; fingerprint: string }>(null);
  const draftKey =
    user?.id && threadId
      ? "happain-video-draft:" + JSON.stringify([user.id, threadId])
      : undefined;
  useEffect(() => {
    if (!draftKey) return;
    try {
      const saved = getSessionComposerDraftStorage()?.getItem(draftKey);
      const draft = saved ? (JSON.parse(saved) as Record<string, unknown>) : {};
      setActive(draft.active === true);
      setBgm(typeof draft.bgm === "string" ? draft.bgm : "");
      setRatio(draft.ratio === "16:9" ? "16:9" : "9:16");
      setSeconds(typeof draft.seconds === "string" ? draft.seconds : "75");
      setCustom(draft.custom === true);
    } catch {
      setActive(false);
      setBgm("");
      setRatio("9:16");
      setSeconds("75");
      setCustom(false);
    }
    setHydrated(draftKey);
  }, [draftKey]);
  useEffect(() => {
    if (!draftKey || hydrated !== draftKey) return;
    try {
      getSessionComposerDraftStorage()?.setItem(
        draftKey,
        JSON.stringify({ active, bgm, ratio, seconds, custom }),
      );
    } catch {
      // The current composer state still works when browser storage is unavailable.
    }
  }, [active, bgm, custom, draftKey, hydrated, ratio, seconds]);
  const musicKey = ["video-creator", "bgm", user?.id];
  const music = useQuery({
    queryKey: musicKey,
    enabled: active && available,
    queryFn: ({ signal }) => videoRequest<Music[]>("/bgm", { signal }),
  });

  async function submit(theme: string) {
    if (!available) throw new Error("video_service_unavailable");
    if (inFlight.current || uploading) throw new Error("video_request_pending");
    const duration = Number(seconds);
    const field = !theme.trim()
      ? "theme"
      : !bgm
        ? "bgm"
        : !/^[0-9]+$/.test(seconds) || duration < 75 || duration > 180
          ? "seconds"
          : undefined;
    if (field) {
      const cause = new Error(
        field === "seconds"
          ? "video_seconds_invalid"
          : `video_${field}_required`,
      );
      setError({ field, cause });
      throw cause;
    }
    if (Array.from(theme.trim()).length > 3000) {
      const cause = new Error("video_theme_too_long");
      setError({ field: "theme", cause });
      throw cause;
    }
    const payload = { theme: theme.trim(), bgm, ratio, seconds: duration };
    const fingerprint = JSON.stringify(payload);
    if (request.current?.fingerprint !== fingerprint)
      request.current = { fingerprint, key: crypto.randomUUID() };
    inFlight.current = true;
    setPending(true);
    setError(undefined);
    try {
      const project = await videoRequest<{ id: string }>(
        "/projects",
        videoJson({ ...payload, request: request.current.key }),
      );
      router.push(`/workspace/video-creator/${project.id}`);
    } catch (cause) {
      const code = cause instanceof Error ? cause.message : "";
      const field =
        code === "video_bgm_required"
          ? "bgm"
          : code === "video_theme_required"
            ? "theme"
            : "request";
      setError({ field, cause });
      throw cause;
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }

  async function upload(file: File) {
    setUploading(true);
    setError(undefined);
    try {
      if (file.size > 50 * 1024 * 1024)
        throw new Error("video_audio_too_large");
      const form = new FormData();
      form.append("file", file);
      const uploaded = await videoRequest<Music>("/bgm", {
        method: "POST",
        body: form,
      });
      await client.invalidateQueries({ queryKey: musicKey });
      setBgm(uploaded.id);
    } catch (cause) {
      setError({ field: "bgm", cause });
    } finally {
      setUploading(false);
    }
  }

  return {
    canAccess,
    available,
    refreshing: status.isFetching,
    refreshStatus: status.refetch,
    active: canAccess && active,
    setActive,
    bgm,
    setBgm,
    ratio,
    setRatio,
    seconds,
    setSeconds,
    custom,
    setCustom,
    pending,
    uploading,
    error,
    setError,
    submit,
    upload,
    music,
  };
}

export function VideoEntry({
  video,
  onOpen,
}: {
  video: ReturnType<typeof useVideoComposer>;
  onOpen: () => void;
}) {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <Suggestion
        icon={VideoIcon}
        suggestion={videoModeLabel(zh)}
        aria-pressed={video.active}
        disabled={
          video.pending ||
          video.uploading ||
          (!video.available && video.refreshing)
        }
        className={cn(
          video.active && "bg-accent text-accent-foreground dark:bg-accent",
        )}
        onClick={() => {
          if (video.active) {
            video.setActive(false);
          } else if (video.available) {
            onOpen();
          } else {
            void video.refreshStatus();
          }
        }}
      />
      {video.available ? (
        <Link
          href="/workspace/video-creator"
          className="text-muted-foreground text-xs hover:underline"
        >
          {zh ? "视频会话" : "Video projects"}
        </Link>
      ) : (
        <span role="status" className="text-muted-foreground text-xs">
          {videoError("video_service_unavailable", zh)}
        </span>
      )}
    </div>
  );
}

export function VideoFields({
  video,
}: {
  video: ReturnType<typeof useVideoComposer>;
}) {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const input = useRef<HTMLInputElement>(null);
  const busy = video.pending || video.uploading;
  const disabled = busy || !video.available;
  const error = (field: Field) =>
    video.error?.field === field ? (
      <span role="alert" className="text-destructive text-xs">
        {videoError(video.error.cause, zh)}
      </span>
    ) : null;
  return (
    <div data-video-fields className="w-full space-y-2 px-1 pb-2 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="bg-muted inline-flex items-center gap-2 rounded-full px-2.5 py-1 text-xs font-medium">
          <VideoIcon className="size-3.5" />
          {videoModeLabel(zh)}
        </span>
        <Button
          type="button"
          size="icon"
          variant="ghost"
          disabled={busy}
          aria-label={zh ? "退出视频模式" : "Exit video mode"}
          onClick={() => video.setActive(false)}
        >
          <XIcon className="size-4" />
        </Button>
      </div>
      <div className="grid items-start gap-2 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)]">
        <div className="min-w-0 space-y-1">
          <label className="flex items-center gap-1 text-xs">
            <Music2Icon className="size-3.5" />
            {zh ? "背景音乐" : "Music"}
          </label>
          <div className="flex gap-1">
            <select
              aria-label={zh ? "背景音乐" : "Background music"}
              className="bg-background min-w-0 flex-1 rounded-md border p-1.5"
              value={video.bgm}
              disabled={disabled}
              onChange={(event) => {
                video.setBgm(event.target.value);
                video.setError(undefined);
              }}
            >
              <option value="">{zh ? "选择 BGM" : "Select music"}</option>
              {video.music.data?.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
            <Button
              type="button"
              size="icon"
              variant="outline"
              aria-label={zh ? "上传背景音乐" : "Upload music"}
              disabled={disabled}
              onClick={() => input.current?.click()}
            >
              <UploadIcon className="size-4" />
            </Button>
          </div>
          <input
            ref={input}
            type="file"
            className="hidden"
            accept=".mp3,.wav,.m4a,.flac,.ogg"
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void video.upload(file);
            }}
          />
          {video.uploading && (
            <span role="status" className="text-muted-foreground text-xs">
              {zh ? "正在分析并归档 BGM…" : "Analyzing and archiving music…"}
            </span>
          )}
          {error("bgm")}
        </div>
        <label className="space-y-1 text-xs">
          <span>{zh ? "画幅" : "Aspect ratio"}</span>
          <select
            className="bg-background block w-full rounded-md border p-1.5 text-sm"
            value={video.ratio}
            disabled={disabled}
            onChange={(event) => video.setRatio(event.target.value)}
          >
            <option value="9:16">{zh ? "竖屏 9:16" : "Portrait 9:16"}</option>
            <option value="16:9">{zh ? "横屏 16:9" : "Landscape 16:9"}</option>
          </select>
        </label>
        <div className="space-y-1">
          <label className="block space-y-1 text-xs">
            <span>{zh ? "时长" : "Duration"}</span>
            <select
              className="bg-background block w-full rounded-md border p-1.5 text-sm"
              value={video.custom ? "custom" : "75"}
              disabled={disabled}
              onChange={(event) => {
                video.setCustom(event.target.value === "custom");
                if (event.target.value === "75") video.setSeconds("75");
              }}
            >
              <option value="75">1:15</option>
              <option value="custom">{zh ? "自定义" : "Custom"}</option>
            </select>
          </label>
          {video.custom && (
            <input
              aria-label={zh ? "自定义秒数" : "Custom seconds"}
              inputMode="numeric"
              className="bg-background w-full rounded-md border p-1.5"
              value={video.seconds}
              onChange={(event) => video.setSeconds(event.target.value)}
              placeholder="75–180"
              disabled={disabled}
            />
          )}
          {error("seconds")}
        </div>
      </div>
      {video.bgm && (
        <audio
          key={video.bgm}
          className="h-8 max-w-full"
          controls
          preload="none"
          src={videoUrl("/bgm/" + video.bgm)}
        />
      )}
      {error("theme")}
      {error("request")}
    </div>
  );
}
