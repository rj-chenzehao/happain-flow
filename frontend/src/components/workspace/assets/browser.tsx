"use client";

import { ChevronLeft, ChevronRight, Folder, LoaderCircle } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { FileTypeIcon } from "@/components/workspace/file-type-icon";
import { GatewayApiError } from "@/core/api/errors";
import type { AssetEntry, AssetPage, AssetSource } from "@/core/assets";

import type { AssetLabels } from "./labels";

export const ASSET_PAGE_SIZE = 30;

export function assetsError(error: unknown, text: AssetLabels) {
  if (!(error instanceof GatewayApiError)) return text.failure;
  if (error.status === 403 && error.message === "assets_access_denied")
    return text.adminRequired;
  if (error.status === 409) {
    if (error.message === "asset_name_conflict") return text.conflict;
    if (error.message === "asset_restore_folder_first")
      return text.restoreFolderFirst;
    if (
      error.message === "asset_folder_cycle" ||
      error.message === "asset_folder_depth"
    )
      return text.invalidMove;
    return text.busy;
  }
  if (error.status === 404) return text.missing;
  if (error.status === 413) return text.tooLarge;
  if (error.status === 400 || error.status === 422) return text.invalid;
  if (error.status >= 500) return text.storageUnavailable;
  return text.failure;
}

const sourceLabels: Record<AssetSource, keyof AssetLabels> = {
  upload: "uploadSource",
  thread: "threadSource",
  project: "projectSource",
  video: "videoSource",
  music: "musicSource",
};

export function sourceLabel(source: AssetSource, text: AssetLabels) {
  return text[sourceLabels[source]];
}

export function assetSize(size: number | null, locale: string) {
  if (size === null) return "—";
  const units = ["B", "KiB", "MiB", "GiB"] as const;
  const unit = Math.min(
    Math.floor(Math.log(Math.max(1, size)) / Math.log(1024)),
    units.length - 1,
  );
  return (
    new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(
      size / 1024 ** unit,
    ) +
    " " +
    units[unit]
  );
}

export function AssetIcon({ entry }: { entry: AssetEntry }) {
  if (entry.kind === "folder")
    return (
      <span className="bg-muted text-foreground flex size-7 shrink-0 items-center justify-center rounded-md">
        <Folder className="size-4" aria-hidden="true" />
      </span>
    );
  return <FileTypeIcon filename={entry.name} compact />;
}

export function AssetBreadcrumbs({
  text,
  trail,
  onNavigate,
}: {
  text: AssetLabels;
  trail: AssetPage["breadcrumbs"];
  onNavigate: (id: string | null) => void;
}) {
  return (
    <nav
      className="flex min-w-0 flex-wrap items-center gap-1"
      aria-label={text.destination}
    >
      <Button
        variant="ghost"
        size="sm"
        className="h-8 px-2"
        onClick={() => onNavigate(null)}
      >
        {text.root}
      </Button>
      {trail.map((item, index) => (
        <div key={item.id} className="flex min-w-0 items-center gap-1">
          <ChevronRight className="text-muted-foreground size-3 shrink-0" />
          {index === trail.length - 1 ? (
            <span
              className="max-w-56 truncate px-2 text-sm font-medium"
              title={item.name}
              aria-current="location"
            >
              {item.name}
            </span>
          ) : (
            <Button
              variant="ghost"
              size="sm"
              className="h-8 max-w-56 px-2"
              onClick={() => onNavigate(item.id)}
            >
              <span className="truncate">{item.name}</span>
            </Button>
          )}
        </div>
      ))}
    </nav>
  );
}

export function AssetPagination({
  text,
  offset,
  total,
  onChange,
}: {
  text: AssetLabels;
  offset: number;
  total: number;
  onChange: (offset: number) => void;
}) {
  if (total <= ASSET_PAGE_SIZE && offset === 0) return null;
  return (
    <div className="flex items-center justify-end gap-2 pt-2">
      <span className="text-muted-foreground mr-1 text-xs tabular-nums">
        {Math.min(total, offset + 1)}–
        {Math.min(total, offset + ASSET_PAGE_SIZE)} / {total}
      </span>
      <Button
        size="icon-sm"
        variant="outline"
        aria-label={text.previous}
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - ASSET_PAGE_SIZE))}
      >
        <ChevronLeft />
      </Button>
      <Button
        size="icon-sm"
        variant="outline"
        aria-label={text.next}
        disabled={offset + ASSET_PAGE_SIZE >= total}
        onClick={() => onChange(offset + ASSET_PAGE_SIZE)}
      >
        <ChevronRight />
      </Button>
    </div>
  );
}

export function AssetListState({
  text,
  pending,
  error,
  empty,
  onRetry,
  children,
}: {
  text: AssetLabels;
  pending: boolean;
  error: unknown;
  empty?: string;
  onRetry: () => void;
  children?: ReactNode;
}) {
  if (pending)
    return (
      <div
        role="status"
        className="text-muted-foreground flex min-h-28 items-center justify-center gap-2 px-4 text-sm"
      >
        <LoaderCircle className="size-4 animate-spin" /> {text.loading}
      </div>
    );
  if (error)
    return (
      <div
        role="alert"
        className="flex min-h-28 flex-wrap items-center justify-center gap-3 px-4 py-5 text-sm"
      >
        <span>{assetsError(error, text)}</span>
        <Button size="sm" variant="outline" onClick={onRetry}>
          {text.retry}
        </Button>
      </div>
    );
  if (empty)
    return (
      <p className="text-muted-foreground px-4 py-12 text-center text-sm">
        {empty}
      </p>
    );
  return children;
}
