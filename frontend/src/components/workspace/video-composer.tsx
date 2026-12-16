"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderOpenIcon, Music2Icon, UploadIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { PromptInputSubmit } from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { InputGroupTextarea } from "@/components/ui/input-group";
import { AssetPicker } from "@/components/workspace/assets/picker";
import { useAssetsStatus } from "@/core/assets";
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
import { isCompositionConfirmEnter, isIMEComposing } from "@/lib/ime";

import { creatorAccessMessage } from "./creator-form";

type Field = "theme" | "bgm" | "seconds" | "request";

export function useVideoComposer(threadId: string | undefined) {
  const { user } = useAuth();
  const router = useRouter();
  const client = useQueryClient();
  const status = useQuery({
    queryKey: ["video-creator", "status", user?.id],
    enabled: user?.system_role === "admin",
    retry: false,
    staleTime: 60_000,
    queryFn: ({ signal }) =>
      videoRequest<{ available: boolean }>("/status", { signal }),
  });
  const canAccess = user?.system_role === "admin" && status.isSuccess;
  const available = canAccess && status.data?.available === true;
  const [active, setActive] = useState(false);
  const [theme, setTheme] = useState("");
  const [bgm, setBgm] = useState("");
  const [seconds, setSeconds] = useState("75");
  const [ratio, setRatio] = useState("9:16");
  const [custom, setCustom] = useState(false);
  const [pending, setPending] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<{ field: Field; cause: unknown }>();
  const [hydrated, setHydrated] = useState<string>();
  const operation = useRef<AbortController | null>(null);
  const request = useRef<{ key: string; fingerprint: string }>(null);
  const draftKey =
    user?.id && threadId
      ? "happain-video-draft:" + JSON.stringify([user.id, threadId])
      : undefined;
  useLayoutEffect(() => {
    setPending(false);
    setUploading(false);
    setError(undefined);
    request.current = null;
    return () => {
      operation.current?.abort();
      operation.current = null;
    };
  }, [draftKey]);
  useEffect(() => {
    if (!draftKey) return;
    try {
      const saved = getSessionComposerDraftStorage()?.getItem(draftKey);
      const draft = saved ? (JSON.parse(saved) as Record<string, unknown>) : {};
      setActive(draft.active === true);
      setTheme(typeof draft.theme === "string" ? draft.theme : "");
      setBgm(typeof draft.bgm === "string" ? draft.bgm : "");
      setRatio(draft.ratio === "16:9" ? "16:9" : "9:16");
      setSeconds(typeof draft.seconds === "string" ? draft.seconds : "75");
      setCustom(draft.custom === true);
    } catch {
      setActive(false);
      setTheme("");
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
        JSON.stringify({ active, theme, bgm, ratio, seconds, custom }),
      );
    } catch {
      // The current composer state still works when browser storage is unavailable.
    }
  }, [active, bgm, custom, draftKey, hydrated, ratio, seconds, theme]);
  const musicKey = ["video-creator", "bgm", user?.id];
  const music = useQuery({
    queryKey: musicKey,
    enabled: hydrated === draftKey && active && available,
    queryFn: ({ signal }) => videoRequest<Music[]>("/bgm", { signal }),
  });

  async function submit() {
    if (!available || operation.current) return;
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
      return;
    }
    if (Array.from(theme.trim()).length > 3000) {
      const cause = new Error("video_theme_too_long");
      setError({ field: "theme", cause });
      return;
    }
    const payload = { theme: theme.trim(), bgm, ratio, seconds: duration };
    const fingerprint = JSON.stringify(payload);
    if (request.current?.fingerprint !== fingerprint)
      request.current = { fingerprint, key: crypto.randomUUID() };
    const controller = new AbortController();
    operation.current = controller;
    setPending(true);
    setError(undefined);
    try {
      const project = await videoRequest<{ id: string }>("/projects", {
        ...videoJson({ ...payload, request: request.current.key }),
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      router.push(`/workspace/video-creator/${project.id}`);
    } catch (cause) {
      if (controller.signal.aborted) return;
      const code = cause instanceof Error ? cause.message : "";
      const field =
        code === "video_bgm_required"
          ? "bgm"
          : code === "video_theme_required" || code === "video_theme_too_long"
            ? "theme"
            : code === "video_seconds_invalid"
              ? "seconds"
              : "request";
      setError({ field, cause });
    } finally {
      if (operation.current === controller) {
        operation.current = null;
        setPending(false);
      }
    }
  }

  async function upload(file: File | string) {
    if (!available || operation.current) return;
    const controller = new AbortController();
    operation.current = controller;
    setUploading(true);
    setError(undefined);
    try {
      let uploaded: Music;
      if (typeof file === "string") {
        uploaded = await videoRequest<Music>(
          "/bgm/from-assets/" + encodeURIComponent(file),
          { method: "POST", signal: controller.signal },
        );
      } else {
        if (file.size > 50 * 1024 * 1024)
          throw new Error("video_audio_too_large");
        const form = new FormData();
        form.append("file", file);
        uploaded = await videoRequest<Music>("/bgm", {
          method: "POST",
          body: form,
          signal: controller.signal,
        });
      }
      if (controller.signal.aborted) return;
      client.setQueryData<Music[]>(musicKey, (previous = []) =>
        previous.some((track) => track.id === uploaded.id)
          ? previous
          : [...previous, uploaded],
      );
      setBgm(uploaded.id);
    } catch (cause) {
      if (!controller.signal.aborted) setError({ field: "bgm", cause });
    } finally {
      if (operation.current === controller) {
        operation.current = null;
        setUploading(false);
      }
    }
  }

  return {
    available,
    statusError: status.error,
    checking: status.isPending,
    refreshing: status.isFetching,
    refreshStatus: status.refetch,
    active: user?.system_role === "admin" && hydrated === draftKey && active,
    setActive,
    theme,
    setTheme,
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

export function VideoComposer({
  video,
  locked,
}: {
  video: ReturnType<typeof useVideoComposer>;
  locked: boolean;
}) {
  const { locale, t } = useI18n();
  const zh = locale === "zh-CN";
  const label = t.creator.videoForm;
  const id = useId();
  const fileInput = useRef<HTMLInputElement>(null);
  const topic = useRef<HTMLTextAreaElement>(null);
  const composing = useRef(false);
  const compositionEnded = useRef(0);
  const [assetPickerOpen, setAssetPickerOpen] = useState(false);
  const assetStatus = useAssetsStatus();
  const busy = locked || video.pending || video.uploading;
  const disabled = busy || !video.available;
  const error = (field: Field) =>
    video.error?.field === field ? (
      <p id={id + field} role="alert" className="text-destructive text-xs">
        {videoError(video.error.cause, zh)}
      </p>
    ) : null;
  const invalid = (field: Field) =>
    video.error?.field === field
      ? { "aria-invalid": true, "aria-describedby": id + field }
      : {};
  const selectClass =
    "border-input bg-background/60 text-foreground focus-visible:ring-ring/50 h-9 w-full min-w-0 rounded-md border px-2.5 text-sm focus-visible:ring-2 focus-visible:outline-none disabled:opacity-50";
  const labelClass =
    "text-muted-foreground shrink-0 text-xs leading-4 font-medium";

  useEffect(() => {
    topic.current?.focus({ preventScroll: true });
  }, []);

  return (
    <form
      aria-label={t.creator.video}
      aria-busy={video.pending}
      className="border-input/75 bg-background/85 focus-within:border-ring/60 @container relative z-10 w-full rounded-2xl border p-2 shadow-xs transition-colors"
      onSubmit={(event) => {
        event.preventDefault();
        if (!disabled) void video.submit();
      }}
    >
      <div
        data-video-fields
        className="border-border/70 space-y-3 border-b px-2 pt-1 pb-3"
      >
        <div className="grid items-start gap-3 @sm:grid-cols-2 @2xl:grid-cols-[minmax(0,2fr)_minmax(0,1.15fr)_minmax(0,1fr)]">
          <div className="min-w-0 space-y-1.5 @sm:col-span-2 @2xl:col-span-1">
            <div className="flex items-center gap-1.5">
              <label
                htmlFor={id + "bgm-control"}
                className={labelClass + " flex items-center gap-1.5"}
              >
                <Music2Icon aria-hidden="true" className="size-3.5" />
                {label.bgm}
              </label>
              <select
                id={id + "bgm-control"}
                className={selectClass}
                value={video.bgm}
                disabled={disabled}
                {...invalid("bgm")}
                onChange={(event) => {
                  video.setBgm(event.target.value);
                  if (video.error?.field === "bgm") video.setError(undefined);
                }}
              >
                <option value="">{label.chooseBgm}</option>
                {video.bgm &&
                  !video.music.data?.some((item) => item.id === video.bgm) && (
                    <option value={video.bgm}>{label.savedBgm}</option>
                  )}
                {video.music.data?.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="shrink-0"
                aria-label={label.uploadBgm}
                title={label.uploadBgm}
                disabled={disabled}
                onClick={() => fileInput.current?.click()}
              >
                <UploadIcon />
              </Button>
              {assetStatus.data?.available && (
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  className="shrink-0"
                  aria-label={label.assetLibrary}
                  title={label.assetLibrary}
                  disabled={disabled}
                  onClick={() => setAssetPickerOpen(true)}
                >
                  <FolderOpenIcon />
                </Button>
              )}
            </div>
            <input
              ref={fileInput}
              type="file"
              className="hidden"
              aria-label={label.uploadBgm}
              accept=".mp3,.wav,.m4a,.flac,.ogg"
              disabled={disabled}
              onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (file) void video.upload(file);
              }}
            />
            <AssetPicker
              open={assetPickerOpen}
              onOpenChange={setAssetPickerOpen}
              kind="audio"
              onSelect={(asset) => void video.upload(asset.id)}
            />
            {video.uploading && (
              <p role="status" className="text-muted-foreground text-xs">
                {label.analyzing}
              </p>
            )}
            {video.music.isError && video.available && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={video.music.isFetching}
                onClick={() => void video.music.refetch()}
              >
                {label.reloadBgm}
              </Button>
            )}
            {error("bgm")}
          </div>
          <label className="flex min-w-0 items-center gap-1.5">
            <span className={labelClass}>{label.ratio}</span>
            <select
              className={selectClass}
              value={video.ratio}
              disabled={busy}
              onChange={(event) => video.setRatio(event.target.value)}
            >
              <option value="9:16">{label.portrait}</option>
              <option value="16:9">{label.landscape}</option>
            </select>
          </label>
          <div className="min-w-0 space-y-1.5">
            <label className="flex items-center gap-1.5">
              <span className={labelClass}>{label.duration}</span>
              <select
                className={selectClass}
                value={video.custom ? "custom" : "75"}
                disabled={busy}
                onChange={(event) => {
                  video.setCustom(event.target.value === "custom");
                  if (event.target.value === "75") video.setSeconds("75");
                  if (video.error?.field === "seconds")
                    video.setError(undefined);
                }}
              >
                <option value="75">1:15</option>
                <option value="custom">{label.custom}</option>
              </select>
            </label>
            {video.custom && (
              <label className="flex items-center gap-1.5">
                <span className={labelClass}>{label.seconds}</span>
                <Input
                  inputMode="numeric"
                  placeholder="75–180"
                  value={video.seconds}
                  disabled={busy}
                  {...invalid("seconds")}
                  onChange={(event) => {
                    video.setSeconds(event.target.value);
                    if (video.error?.field === "seconds")
                      video.setError(undefined);
                  }}
                />
              </label>
            )}
            {error("seconds")}
          </div>
        </div>
        {video.available && video.bgm && (
          <audio
            key={video.bgm}
            aria-label={label.listen}
            className="h-9 w-full max-w-72"
            controls
            preload="none"
            src={videoUrl("/bgm/" + encodeURIComponent(video.bgm))}
          />
        )}
      </div>
      <div className="flex items-start gap-2 px-2">
        <label htmlFor={id + "topic"} className={labelClass + " pt-4"}>
          {t.creator.videoTopic}
        </label>
        <InputGroupTextarea
          ref={topic}
          id={id + "topic"}
          placeholder={label.topicPlaceholder}
          className="max-h-60 min-h-30 min-w-0 overflow-y-auto px-2 py-3 leading-6"
          value={video.theme}
          disabled={busy}
          {...invalid("theme")}
          onChange={(event) => {
            video.setTheme(event.target.value);
            if (video.error?.field === "theme") video.setError(undefined);
          }}
          onCompositionStart={() => {
            composing.current = true;
          }}
          onCompositionEnd={() => {
            composing.current = false;
            compositionEnded.current = Date.now();
          }}
          onKeyDown={(event) => {
            if (isCompositionConfirmEnter(event, compositionEnded.current)) {
              event.preventDefault();
              return;
            }
            if (
              event.key === "Enter" &&
              !event.shiftKey &&
              !isIMEComposing(event, composing.current)
            ) {
              event.preventDefault();
              if (!disabled) event.currentTarget.form?.requestSubmit();
            }
          }}
        />
      </div>
      {(video.error?.field === "theme" || video.error?.field === "request") && (
        <div className="px-2 pb-2">
          {error("theme")}
          {error("request")}
        </div>
      )}
      {!video.available && (
        <div className="flex flex-wrap items-center gap-x-2 px-2 pb-1">
          <p role="status" className="text-muted-foreground text-xs">
            {creatorAccessMessage(t.creator, video.checking, video.statusError)}
          </p>
          {!video.checking && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={video.refreshing}
              onClick={() => void video.refreshStatus()}
            >
              {t.creator.retry}
            </Button>
          )}
        </div>
      )}
      <div className="flex justify-end px-2 pb-1">
        <PromptInputSubmit
          className="shrink-0 rounded-full"
          variant="default"
          status={video.pending ? "submitted" : "ready"}
          disabled={disabled}
          aria-label={t.inputBox.send}
          title={t.inputBox.send}
        />
      </div>
    </form>
  );
}
