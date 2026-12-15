"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { PauseIcon, UploadIcon, XIcon } from "lucide-react";
import { type RefObject, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  type AssetStatus,
  type AssetUpload,
  assetJson,
  assetMessage,
  assetRequest,
  assetSize,
  resumeAssetUpload,
} from "@/core/assets";

export function AssetUploads({
  status,
  parent,
  viewer,
  incoming,
  clearIncoming,
  inputRef,
  zh,
}: {
  status: AssetStatus;
  parent: string;
  viewer: string;
  incoming: File[];
  clearIncoming: () => void;
  inputRef: RefObject<HTMLInputElement | null>;
  zh: boolean;
}) {
  const queryClient = useQueryClient();
  const active = useRef<AbortController | null>(null);
  const alive = useRef(true);
  const [progress, setProgress] = useState<{
    id: string;
    name: string;
    loaded: number;
    size: number;
  }>();
  const [renames, setRenames] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const uploads = useQuery({
    queryKey: ["assets", "uploads", viewer],
    queryFn: ({ signal }) =>
      assetRequest<AssetUpload[]>("/uploads", { signal }),
    retry: false,
  });
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      active.current?.abort();
    };
  }, []);

  async function run(files: File[], resume?: AssetUpload, override?: string) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setError("");
    const failures: string[] = [];
    async function process(file?: File) {
      if (file && file.size > status.max_size) {
        failures.push(
          file.name + " · " + (zh ? "超过 2 GiB" : "Exceeds 2 GiB"),
        );
        return;
      }
      if (!resume && !file) return;
      try {
        controller.signal.throwIfAborted();
        const session = resume
          ? await assetRequest<AssetUpload>("/uploads/" + resume.id, {
              signal: controller.signal,
            })
          : file &&
            (await assetRequest<AssetUpload>(
              "/uploads",
              assetJson(
                "POST",
                { parent, name: file.name, size: file.size },
                controller.signal,
              ),
            ));
        if (!session) return;
        if (alive.current)
          setProgress({
            id: session.id,
            name: session.name,
            loaded: session.offset,
            size: session.size,
          });
        await resumeAssetUpload({
          session,
          file,
          signal: controller.signal,
          chunkSize: status.chunk_size,
          name: override,
          onProgress: (loaded) => {
            if (alive.current)
              setProgress({
                id: session.id,
                name: session.name,
                loaded,
                size: session.size,
              });
          },
        });
      } catch (cause) {
        if (!controller.signal.aborted)
          failures.push(
            (file?.name ?? resume?.name ?? "") +
              " · " +
              assetMessage(cause, zh),
          );
      }
    }
    try {
      if (resume) await process(files[0]);
      else
        for (const file of files) {
          if (controller.signal.aborted) break;
          await process(file);
        }
    } finally {
      active.current = null;
      if (alive.current) {
        setProgress(undefined);
        setError(failures.join("\n"));
        void queryClient.invalidateQueries({
          queryKey: ["assets", "entries", viewer],
        });
        void uploads.refetch();
      }
    }
  }
  useEffect(() => {
    if (!incoming.length || active.current) return;
    clearIncoming();
    void run(incoming);
    // The queued files belong to the directory that rendered this panel.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [incoming, clearIncoming, progress]);

  return (
    <>
      <input
        ref={inputRef}
        type="file"
        multiple
        hidden
        aria-label={zh ? "选择素材文件" : "Choose asset files"}
        onChange={(event) => {
          const files = Array.from(event.currentTarget.files ?? []);
          event.currentTarget.value = "";
          if (files.length) void run(files);
        }}
      />
      {error && (
        <p
          role="alert"
          className="border-destructive/30 bg-destructive/5 text-destructive rounded-lg border px-4 py-3 text-sm whitespace-pre-line"
        >
          {error}
        </p>
      )}
      {progress || uploads.data?.length ? (
        <section
          className="bg-card space-y-2 rounded-lg border p-3"
          aria-label={zh ? "上传队列" : "Upload queue"}
        >
          {progress && (
            <div className="flex items-center gap-3 text-sm">
              <UploadIcon className="size-4 shrink-0" />
              <span className="min-w-0 flex-1 truncate">{progress.name}</span>
              <progress
                className="w-24 accent-current sm:w-40"
                max={progress.size || 1}
                value={progress.loaded}
              />
              <span className="text-muted-foreground hidden sm:inline">
                {assetSize(progress.loaded)} / {assetSize(progress.size)}
              </span>
              <Button
                type="button"
                size="icon-sm"
                variant="outline"
                aria-label={zh ? "暂停上传" : "Pause upload"}
                onClick={() => active.current?.abort()}
              >
                <PauseIcon />
              </Button>
            </div>
          )}
          {uploads.data
            ?.filter((item) => item.id !== progress?.id)
            .map((item) => (
              <div
                key={item.id}
                className="flex flex-wrap items-center gap-2 text-sm"
              >
                <div className="min-w-24 flex-1 truncate" title={item.name}>
                  {item.name}
                  <span className="text-muted-foreground ms-2">
                    {assetSize(item.offset)} / {assetSize(item.size)}
                  </span>
                </div>
                {item.offset === item.size ? (
                  <>
                    <Input
                      className="w-40"
                      aria-label={zh ? "保存名称" : "Save as"}
                      value={renames[item.id] ?? item.name}
                      onChange={(event) =>
                        setRenames({
                          ...renames,
                          [item.id]: event.target.value,
                        })
                      }
                    />
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={!!progress}
                      onClick={() => void run([], item, renames[item.id])}
                    >
                      {zh ? "完成上传" : "Finish upload"}
                    </Button>
                  </>
                ) : (
                  <label
                    className="border-input hover:bg-accent inline-flex h-8 cursor-pointer items-center rounded-md border px-3 text-sm focus-within:ring-2"
                    aria-disabled={!!progress}
                  >
                    {zh ? "续传" : "Resume"}
                    <input
                      disabled={!!progress}
                      type="file"
                      className="sr-only"
                      onChange={(event) => {
                        const file = event.currentTarget.files?.[0];
                        event.currentTarget.value = "";
                        if (file) void run([file], item);
                      }}
                    />
                  </label>
                )}
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label={zh ? "放弃上传" : "Discard upload"}
                  disabled={!!progress}
                  onClick={async () => {
                    try {
                      await assetRequest("/uploads/" + item.id, {
                        method: "DELETE",
                      });
                      await uploads.refetch();
                    } catch (cause) {
                      if (alive.current) setError(assetMessage(cause, zh));
                    }
                  }}
                >
                  <XIcon />
                </Button>
              </div>
            ))}
        </section>
      ) : null}
    </>
  );
}
