"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { FolderOpenIcon, SearchIcon } from "lucide-react";
import { useDeferredValue, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  type AssetEntry,
  assetMessage,
  assetSize,
  listAssets,
  useAssetStatus,
} from "@/core/assets";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

type Props = {
  disabled?: boolean;
  maxBytes: number;
  onSelect: (entry: AssetEntry, signal: AbortSignal) => Promise<void>;
};

export function AssetPicker({ disabled, maxBytes, onSelect }: Props) {
  const { user } = useAuth();
  const { locale } = useI18n();
  const zh = locale.startsWith("zh");
  const status = useAssetStatus();
  const [open, setOpen] = useState(false);
  const [parent, setParent] = useState("");
  const [search, setSearch] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const q = useDeferredValue(search.trim());
  const list = useInfiniteQuery({
    queryKey: ["assets", "entries", user?.id, "picker", parent, q],
    enabled: open && !!status.data,
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) =>
      listAssets({ parent, q, offset: pageParam }, signal),
    getNextPageParam: (page) => page.next ?? undefined,
    retry: false,
  });
  useEffect(() => () => controller.current?.abort(), []);
  if (!status.data) return null;
  return (
    <>
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        disabled={disabled}
        aria-label={zh ? "从素材选择" : "Choose from assets"}
        title={zh ? "从素材选择" : "Choose from assets"}
        onClick={() => {
          setError("");
          setParent("");
          setSearch("");
          setOpen(true);
        }}
      >
        <FolderOpenIcon />
      </Button>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (!pending) setOpen(next);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {zh ? "从素材选择" : "Choose from assets"}
            </DialogTitle>
            <DialogDescription>
              {maxBytes < 0
                ? zh
                  ? "当前没有可用的附件名额或空间。"
                  : "The conversation has no attachment slots or space left."
                : (zh ? "当前最多可添加 " : "Available attachment size ") +
                  assetSize(maxBytes)}
            </DialogDescription>
          </DialogHeader>
          <div className="relative">
            <SearchIcon className="absolute start-3 top-2.5 size-4" />
            <Input
              className="ps-9"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              aria-label={zh ? "搜索素材" : "Search assets"}
              placeholder={zh ? "搜索素材" : "Search assets"}
            />
          </div>
          <div className="flex flex-wrap items-center gap-1 text-sm">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                setSearch("");
                setParent("");
              }}
            >
              {zh ? "根目录" : "Root"}
            </Button>
            {list.data?.pages[0]?.breadcrumbs.map((entry) => (
              <Button
                type="button"
                key={entry.id}
                size="sm"
                variant="ghost"
                onClick={() => {
                  setSearch("");
                  setParent(entry.id);
                }}
              >
                {entry.name}
              </Button>
            ))}
          </div>
          <div className="max-h-64 space-y-1 overflow-auto rounded-lg border p-2">
            {list.isPending && (
              <p className="text-muted-foreground p-2 text-sm">
                {zh ? "加载中…" : "Loading…"}
              </p>
            )}
            {!list.isPending &&
              !list.isError &&
              list.data?.pages.every((page) => !page.items.length) && (
                <p className="text-muted-foreground p-2 text-sm">
                  {zh ? "没有匹配的素材" : "No matching assets"}
                </p>
              )}
            {list.data?.pages
              .flatMap((page) => page.items)
              .map((entry) => (
                <Button
                  key={entry.id}
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="flex w-full justify-start"
                  disabled={
                    pending ||
                    (entry.kind === "file" &&
                      (maxBytes < 0 || entry.size > maxBytes))
                  }
                  onClick={async () => {
                    if (entry.kind === "folder") {
                      setSearch("");
                      setParent(entry.id);
                      return;
                    }
                    if (controller.current) return;
                    const request = new AbortController();
                    controller.current = request;
                    setPending(true);
                    setError("");
                    try {
                      await onSelect(entry, request.signal);
                      if (!request.signal.aborted) setOpen(false);
                    } catch (cause) {
                      if (!request.signal.aborted)
                        setError(assetMessage(cause, zh));
                    } finally {
                      controller.current = null;
                      if (!request.signal.aborted) setPending(false);
                    }
                  }}
                >
                  <span className="min-w-0 flex-1 truncate text-start">
                    {entry.name}
                  </span>
                  <span className="text-muted-foreground">
                    {entry.kind === "folder"
                      ? zh
                        ? "文件夹"
                        : "Folder"
                      : assetSize(entry.size)}
                  </span>
                </Button>
              ))}
            {list.hasNextPage && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => void list.fetchNextPage()}
              >
                {zh ? "加载更多" : "Load more"}
              </Button>
            )}
          </div>
          {(error || list.isError) && (
            <p role="alert" className="text-destructive text-sm">
              {error || assetMessage(list.error, zh)}
            </p>
          )}
          {pending && (
            <p className="text-muted-foreground text-sm" role="status">
              {zh ? "正在添加附件…" : "Attaching file…"}
            </p>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
