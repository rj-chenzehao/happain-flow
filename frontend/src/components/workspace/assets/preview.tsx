"use client";

import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { BinaryExtensionPreview } from "@/components/workspace/artifacts/plugin-artifact-preview";
import { fetch } from "@/core/api/fetcher";
import { assetsContentUrl, type AssetEntry } from "@/core/assets";
import { useAuth } from "@/core/auth/AuthProvider";
import { useArtifactPreviewRenderer } from "@/core/extensions/artifact-previews";
import { useI18n } from "@/core/i18n/hooks";

import { assetSize, sourceLabel } from "./browser";
import { assetLabels } from "./labels";

const TEXT_PREVIEW_SIZE = 256 * 1024;

export function AssetPreview({
  entry,
  onClose,
}: {
  entry: AssetEntry;
  onClose: () => void;
}) {
  const { locale } = useI18n();
  const text = assetLabels(locale);
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[min(80dvh,56rem)] flex-col sm:max-w-4xl">
        <DialogHeader className="min-w-0 pr-8">
          <DialogTitle className="truncate text-left" title={entry.name}>
            {entry.name}
          </DialogTitle>
          <DialogDescription className="flex flex-wrap gap-x-3 gap-y-1 text-left">
            <span>{text[entry.category ?? "other"]}</span>
            <span>{assetSize(entry.size, locale)}</span>
            {entry.source && <span>{sourceLabel(entry.source, text)}</span>}
            <span>{new Date(entry.updated_at).toLocaleString(locale)}</span>
          </DialogDescription>
        </DialogHeader>
        <div className="bg-muted/30 min-h-0 flex-1 overflow-auto rounded-lg border">
          <AssetPreviewContent key={entry.id} entry={entry} />
        </div>
        <div className="flex justify-end">
          <Button variant="outline" asChild>
            <a href={assetsContentUrl(entry.id, true)}>
              <Download />
              {text.download}
            </a>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function AssetPreviewContent({ entry }: { entry: AssetEntry }) {
  const { locale } = useI18n();
  const text = assetLabels(locale);
  const { match, isLoading, viewerId } = useArtifactPreviewRenderer(entry.name);
  const [mediaFailed, setMediaFailed] = useState(false);
  const url = assetsContentUrl(entry.id);
  const type = entry.media_type?.toLowerCase().split(";")[0] ?? "";
  const unsafe =
    ["text/html", "application/xhtml+xml", "image/svg+xml"].includes(type) ||
    /.(?:html?|xhtml|svgz?)$/i.test(entry.name);
  const fallback = (message: string) => (
    <p className="text-muted-foreground p-8 text-center text-sm">{message}</p>
  );
  if (mediaFailed) return fallback(text.previewError);
  if (unsafe) return fallback(text.previewUnavailable);
  if (type.startsWith("image/"))
    return (
      <div className="flex size-full items-center justify-center p-4">
        <img
          src={url}
          alt={entry.name}
          className="max-h-full max-w-full object-contain"
          onError={() => setMediaFailed(true)}
        />
      </div>
    );
  if (type.startsWith("audio/"))
    return (
      <div className="flex size-full items-center justify-center p-4">
        <audio
          aria-label={entry.name}
          src={url}
          controls
          preload="metadata"
          className="w-full max-w-lg"
          onError={() => setMediaFailed(true)}
        />
      </div>
    );
  if (type.startsWith("video/"))
    return (
      <video
        aria-label={entry.name}
        src={url}
        controls
        preload="metadata"
        className="size-full"
        onError={() => setMediaFailed(true)}
      />
    );
  if (type === "application/pdf")
    return (
      <iframe src={url} title={entry.name} className="size-full border-0" />
    );
  if (type.startsWith("text/") || type === "application/json")
    return <AssetTextPreview entry={entry} />;
  if (isLoading) return fallback(text.loading);
  if (match && viewerId)
    return (
      <BinaryExtensionPreview
        renderer={match.renderer}
        filename={entry.name}
        url={url}
        identity={"asset:" + entry.id}
        viewerId={viewerId}
        rendererKey={match.contribution.namespace + ":" + match.renderer.id}
        renderError={(retry) => (
          <div className="space-y-3 p-6 text-center text-sm">
            <p>{text.previewError}</p>
            <Button variant="outline" size="sm" onClick={retry}>
              {text.retry}
            </Button>
          </div>
        )}
      />
    );
  return fallback(text.previewUnavailable);
}

function AssetTextPreview({ entry }: { entry: AssetEntry }) {
  const { locale, t } = useI18n();
  const text = assetLabels(locale);
  const { user } = useAuth();
  const query = useQuery({
    queryKey: ["assets", user?.id, "preview", entry.id],
    retry: false,
    queryFn: async ({ signal }) => {
      if (entry.size === 0) return "";
      const response = await fetch(assetsContentUrl(entry.id), {
        cache: "no-store",
        signal,
        headers: { Range: "bytes=0-" + (TEXT_PREVIEW_SIZE - 1) },
      });
      if (!response.ok || !response.body)
        throw new Error("asset_preview_failed");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let size = 0;
      let content = "";
      try {
        while (size < TEXT_PREVIEW_SIZE) {
          const { done, value } = await reader.read();
          if (done) break;
          const chunk = value.subarray(0, TEXT_PREVIEW_SIZE - size);
          content += decoder.decode(chunk, { stream: true });
          size += chunk.byteLength;
        }
      } finally {
        await reader.cancel().catch(() => undefined);
        reader.releaseLock();
      }
      return content + decoder.decode();
    },
  });
  if (query.isPending)
    return <p className="text-muted-foreground p-4 text-sm">{text.loading}</p>;
  if (query.isError)
    return (
      <p role="alert" className="text-muted-foreground p-4 text-sm">
        {text.previewError}
      </p>
    );
  return (
    <>
      {(entry.size ?? 0) > TEXT_PREVIEW_SIZE && (
        <p className="text-muted-foreground border-b px-4 py-2 text-xs">
          {t.artifactPreview.limited(
            assetSize(TEXT_PREVIEW_SIZE, locale),
            assetSize(entry.size, locale),
          )}
        </p>
      )}
      <pre className="p-4 text-sm break-words whitespace-pre-wrap">
        {query.data}
      </pre>
    </>
  );
}
