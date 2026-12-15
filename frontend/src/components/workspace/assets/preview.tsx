"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { DownloadIcon, Maximize2Icon, Minimize2Icon } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ArtifactTablePreview } from "@/components/workspace/artifacts/artifact-table-preview";
import { LibraryOfficePreview } from "@/components/workspace/artifacts/plugin-artifact-preview";
import { fetch } from "@/core/api/fetcher";
import {
  type AssetEntry,
  assetJson,
  assetMessage,
  assetRequest,
  assetUrl,
} from "@/core/assets";

const image = /\.(png|jpe?g|gif|webp|avif|bmp|ico)$/i;
const audio = /\.(mp3|wav|ogg|m4a|flac|aac)$/i;
const video = /\.(mp4|webm|ogv)$/i;
const office = /\.(docx|xlsx|pptx)$/i;
const text =
  /\.(txt|md|csv|tsv|json|xml|html|yaml|yml|log|toml|ini|py|js|ts|css|sql|sh)$/i;

export function AssetPreview({
  entry,
  zh,
}: {
  entry: AssetEntry;
  zh: boolean;
}) {
  const path = "/entries/" + entry.id;
  const direct = assetUrl(path + "/content");
  const [nativeFailed, setNativeFailed] = useState(false);
  const [zoom, setZoom] = useState(false);
  const [started, setStarted] = useState(false);
  const { name } = entry;
  const isImage = image.test(name);
  const isAudio = audio.test(name);
  const isVideo = video.test(name);
  const isPdf = /\.pdf$/i.test(name);
  const isText = text.test(name);
  const useConverter =
    !isPdf &&
    !isText &&
    (!office.test(name) || nativeFailed) &&
    ((!isImage && !isAudio && !isVideo) || nativeFailed);
  const sample = useQuery({
    queryKey: ["assets", "text", entry.id],
    queryFn: ({ signal }) =>
      assetRequest<{ content: string; truncated: boolean }>(path + "/text", {
        signal,
      }),
    enabled: isText,
    retry: false,
  });
  const converted = useQuery({
    queryKey: ["assets", "preview", entry.id, name],
    enabled: useConverter,
    retry: false,
    queryFn: async ({ signal }) => {
      const response = await fetch(assetUrl(path + "/preview"), {
        headers: { Range: "bytes=0-0" },
        signal,
      });
      if (!response.ok) throw new Error("preview_unsupported");
      const mime = response.headers.get("Content-Type");
      if (mime?.startsWith("application/json"))
        return (await response.json()) as {
          status: "pending" | "failed";
          active: boolean;
        };
      await response.body?.cancel();
      return { status: "ready" as const, mime };
    },
    refetchInterval: (query) =>
      query.state.data?.status === "pending" &&
      (query.state.data.active || started)
        ? 1500
        : false,
  });
  const generate = useMutation({
    mutationFn: () => assetRequest(path + "/preview", assetJson("POST", {})),
    onSuccess: async () => {
      setStarted(true);
      await converted.refetch();
    },
  });
  const download = (
    <Button size="sm" variant="outline" asChild>
      <a href={direct + "?download=true"}>
        <DownloadIcon />
        {zh ? "下载原件" : "Download original"}
      </a>
    </Button>
  );
  const notice = (message: string, action?: () => void, label?: string) => (
    <div className="flex min-h-48 flex-col items-center justify-center gap-3 p-6 text-center">
      <p className="text-muted-foreground text-sm">{message}</p>
      <div className="flex flex-wrap justify-center gap-2">
        {action && (
          <Button size="sm" onClick={action}>
            {label ?? (zh ? "重试预览" : "Retry preview")}
          </Button>
        )}
        {download}
      </div>
    </div>
  );
  const renderPdf = (url: string) => (
    <iframe
      src={url}
      title={name}
      className="min-h-96 w-full flex-1 rounded-lg border"
    />
  );
  const renderMedia = (
    url: string,
    kind: "audio" | "video",
    onError?: () => void,
  ) =>
    kind === "audio" ? (
      <div className="bg-muted/30 grid min-h-48 place-items-center p-5">
        <audio
          src={url}
          controls
          preload="metadata"
          onError={onError}
          className="w-full"
        />
      </div>
    ) : (
      <video
        src={url}
        controls
        playsInline
        preload="metadata"
        onError={onError}
        className="w-full rounded-lg bg-black"
      />
    );
  const renderImage = (url: string, onError?: () => void) => (
    <div className="bg-muted/50 relative max-h-[65vh] overflow-auto rounded-lg p-3">
      {/* The protected source uses browser cookies and native decoding. */}
      <img
        src={url}
        alt={name}
        onError={onError}
        className={
          zoom
            ? "max-w-none min-w-full"
            : "mx-auto max-h-[57vh] max-w-full object-contain"
        }
      />
      <Button
        size="icon-sm"
        variant="secondary"
        className="absolute top-3 right-3"
        onClick={() => setZoom(!zoom)}
        aria-label={
          zoom ? (zh ? "适应窗口" : "Fit image") : zh ? "放大" : "Zoom"
        }
      >
        {zoom ? <Minimize2Icon /> : <Maximize2Icon />}
      </Button>
    </div>
  );
  if (isPdf) return renderPdf(direct);
  if (office.test(name) && !nativeFailed)
    return (
      <div className="h-[62vh] min-h-80 overflow-hidden rounded-lg border">
        <LibraryOfficePreview
          filename={name}
          url={direct}
          fallback={() =>
            notice(
              zh
                ? "可由本机 LibreOffice 生成 PDF 预览。"
                : "Generate a PDF preview with local LibreOffice.",
              () => setNativeFailed(true),
              zh ? "使用 PDF 预览" : "Use PDF preview",
            )
          }
        />
      </div>
    );
  if (isText) {
    if (sample.isPending) return notice(zh ? "正在读取文件…" : "Reading file…");
    if (!sample.data)
      return notice(
        assetMessage(sample.error, zh),
        () => void sample.refetch(),
      );
    if (/.(csv|tsv)$/i.test(name)) {
      return (
        <div className="h-[62vh] min-h-80 overflow-hidden rounded-lg border">
          <ArtifactTablePreview
            content={sample.data.content}
            truncated={sample.data.truncated}
            delimiter={/.tsv$/i.test(name) ? "	" : ","}
            identity={entry.id}
          />
        </div>
      );
    }
    return (
      <div className="bg-muted/30 max-h-[65vh] overflow-auto rounded-lg border p-4">
        {sample.data.truncated && (
          <p className="mb-3 text-sm">
            {zh ? "显示前 1 MiB" : "Showing the first 1 MiB"}
          </p>
        )}
        <pre className="font-mono text-sm break-words whitespace-pre-wrap">
          {sample.data.content}
        </pre>
      </div>
    );
  }
  if (!useConverter) {
    if (isImage) return renderImage(direct, () => setNativeFailed(true));
    if (isAudio || isVideo)
      return renderMedia(direct, isAudio ? "audio" : "video", () =>
        setNativeFailed(true),
      );
  }
  if (converted.data?.status === "ready") {
    const url = assetUrl(path + "/preview");
    if (converted.data.mime === "application/pdf") return renderPdf(url);
    if (converted.data.mime?.startsWith("image/")) return renderImage(url);
    return renderMedia(
      url,
      converted.data.mime?.startsWith("audio/") ? "audio" : "video",
    );
  }
  if (converted.error) return notice(assetMessage(converted.error, zh));
  if (generate.error)
    return notice(assetMessage(generate.error, zh), () => generate.mutate());
  if (
    converted.isPending ||
    generate.isPending ||
    (converted.data?.status === "pending" && converted.data.active)
  ) {
    return notice(zh ? "正在准备预览…" : "Preparing preview…");
  }
  const failed = converted.data?.status === "failed";
  return notice(
    failed
      ? assetMessage(new Error("preview_failed"), zh)
      : zh
        ? "可生成一个供浏览器使用的预览。"
        : "Generate a browser-compatible preview.",
    () => generate.mutate(),
    zh
      ? failed
        ? "重新转换"
        : "生成预览"
      : failed
        ? "Convert again"
        : "Generate preview",
  );
}
