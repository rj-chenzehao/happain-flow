"use client";

import { RotateCw, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { v4 as uuid } from "uuid";

import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { GatewayApiError } from "@/core/api/errors";
import { uploadAsset } from "@/core/assets";

import { assetsError } from "./browser";
import type { AssetLabels } from "./labels";

interface UploadEntry {
  key: string;
  requestId: string;
  file: File;
  name: string;
  parentId: string | null;
  progress: number;
  state: "waiting" | "uploading" | "uploaded" | "error" | "canceled";
  error?: unknown;
}

export function useAssetUploads(onSaved: () => void) {
  const [entries, setEntries] = useState<UploadEntry[]>([]);
  const running = useRef(new Map<string, AbortController>());
  const skipped = useRef(new Set<string>());
  const lifetime = useRef<AbortController | null>(null);

  useEffect(() => {
    const requests = running.current;
    const controller = new AbortController();
    lifetime.current = controller;
    return () => {
      controller.abort();
      for (const request of requests.values()) request.abort();
      requests.clear();
    };
  }, []);

  function update(key: string, patch: Partial<UploadEntry>) {
    setEntries((current) =>
      current.map((entry) =>
        entry.key === key ? { ...entry, ...patch } : entry,
      ),
    );
  }

  async function upload(entry: UploadEntry) {
    const mounted = lifetime.current?.signal;
    if (mounted?.aborted || running.current.has(entry.key)) return;
    const request = new AbortController();
    running.current.set(entry.key, request);
    update(entry.key, { state: "uploading", progress: 0, error: undefined });
    try {
      await uploadAsset({
        ...entry,
        signal: request.signal,
        onProgress: (progress) => update(entry.key, { progress }),
      });
      if (!request.signal.aborted && !mounted?.aborted) {
        update(entry.key, { state: "uploaded", progress: 100 });
        onSaved();
      }
    } catch (error) {
      if (!mounted?.aborted)
        update(entry.key, {
          state: request.signal.aborted ? "canceled" : "error",
          error,
        });
    } finally {
      running.current.delete(entry.key);
    }
  }

  async function add(files: FileList | File[], parentId: string | null) {
    const added = Array.from(files, (file): UploadEntry => {
      const key = uuid();
      return {
        key,
        requestId: key,
        file,
        name: file.name,
        parentId,
        progress: 0,
        state: "waiting",
      };
    });
    setEntries((current) => [
      ...current.filter((entry) => entry.state !== "uploaded"),
      ...added,
    ]);
    for (const entry of added) {
      if (!skipped.current.delete(entry.key)) await upload(entry);
    }
  }

  function retry(entry: UploadEntry, name = entry.name) {
    const requestId = name === entry.name ? entry.requestId : uuid();
    const next = { ...entry, name, requestId };
    update(entry.key, { name, requestId });
    return upload(next);
  }

  function cancel(entry: UploadEntry) {
    running.current.get(entry.key)?.abort();
    update(entry.key, { state: "canceled" });
  }

  function dismiss(entry: UploadEntry) {
    if (entry.state === "waiting") skipped.current.add(entry.key);
    setEntries((current) => current.filter((item) => item.key !== entry.key));
  }

  return { entries, add, retry, cancel, dismiss };
}

export function AssetUploadQueue({
  uploads,
  text,
  onRename,
}: {
  uploads: ReturnType<typeof useAssetUploads>;
  text: AssetLabels;
  onRename: (entry: UploadEntry) => void;
}) {
  if (!uploads.entries.length) return null;
  return (
    <section
      aria-label={text.uploadQueue}
      className="bg-card rounded-lg border px-4 py-3"
    >
      <h2 className="mb-2 text-sm font-medium">{text.uploadQueue}</h2>
      <ul className="divide-y">
        {uploads.entries.map((entry) => (
          <li key={entry.key} className="flex items-center gap-2 py-2">
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm" title={entry.name}>
                {entry.name}
              </p>
              <p className="text-muted-foreground text-xs" aria-live="polite">
                {entry.state === "error"
                  ? assetsError(entry.error, text)
                  : entry.state === "uploading" && entry.progress === 100
                    ? text.saving
                    : entry.state === "uploading"
                      ? entry.progress + "%"
                      : text[entry.state]}
              </p>
              {entry.state === "uploading" && (
                <Progress
                  value={entry.progress}
                  aria-label={entry.name}
                  className="mt-2 h-1 max-w-sm"
                />
              )}
            </div>
            {entry.state === "error" &&
              entry.error instanceof GatewayApiError &&
              entry.error.message === "asset_name_conflict" && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => onRename(entry)}
                >
                  {text.rename}
                </Button>
              )}
            {(entry.state === "error" || entry.state === "canceled") && (
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={entry.name + " · " + text.retry}
                title={text.retry}
                onClick={() => void uploads.retry(entry)}
              >
                <RotateCw />
              </Button>
            )}
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={entry.name + " · " + text.cancel}
              title={text.cancel}
              onClick={() =>
                entry.state === "uploading"
                  ? uploads.cancel(entry)
                  : uploads.dismiss(entry)
              }
            >
              <X />
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
