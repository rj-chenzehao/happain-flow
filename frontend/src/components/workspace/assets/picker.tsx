"use client";

import { useDeferredValue, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useAssets, type AssetEntry, type AssetKind } from "@/core/assets";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

import {
  ASSET_PAGE_SIZE,
  AssetBreadcrumbs,
  AssetIcon,
  AssetListState,
  AssetPagination,
} from "./browser";
import { assetLabels } from "./labels";

interface AssetPickerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSelect: (asset: AssetEntry) => void;
  kind?: AssetKind;
  title?: string;
}

export function AssetPicker(props: AssetPickerProps) {
  const { user } = useAuth();
  const { locale } = useI18n();
  const text = assetLabels(locale);
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      {props.open && user && (
        <DialogContent className="flex max-h-[85dvh] flex-col sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>{props.title ?? text.select}</DialogTitle>
            <DialogDescription className="sr-only">
              {text.library}
            </DialogDescription>
          </DialogHeader>
          <AssetPickerList
            key={user.id}
            kind={props.kind}
            onSelect={(entry) => {
              props.onSelect(entry);
              props.onOpenChange(false);
            }}
          />
        </DialogContent>
      )}
    </Dialog>
  );
}

export function FolderPicker({
  excluded,
  onSelect,
  pending,
}: {
  excluded: Set<string>;
  onSelect: (parentId: string | null) => void;
  pending: boolean;
}) {
  const { locale } = useI18n();
  const text = assetLabels(locale);
  const [parentId, setParentId] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const list = useAssets({
    parentId,
    kind: "folder",
    offset,
    limit: ASSET_PAGE_SIZE,
  });
  const page = list.data;
  const navigate = (id: string | null) => {
    setParentId(id);
    setOffset(0);
  };
  return (
    <>
      <AssetBreadcrumbs
        text={text}
        trail={page?.breadcrumbs ?? []}
        onNavigate={navigate}
      />
      <div className="min-h-24 flex-1 overflow-auto rounded-md border">
        <AssetListState
          text={text}
          pending={list.isPending}
          error={list.error}
          empty={page?.items.length === 0 ? text.empty : undefined}
          onRetry={() => void list.refetch()}
        >
          {page?.items.map((entry) => (
            <button
              key={entry.id}
              type="button"
              disabled={pending || excluded.has(entry.id)}
              className="hover:bg-muted flex w-full items-center gap-2 border-b px-3 py-2 text-left text-sm last:border-0 disabled:opacity-50"
              onClick={() => navigate(entry.id)}
            >
              <AssetIcon entry={entry} />{" "}
              <span className="truncate">{entry.name}</span>
            </button>
          ))}
        </AssetListState>
      </div>
      <AssetPagination
        text={text}
        offset={offset}
        total={page?.total ?? 0}
        onChange={setOffset}
      />
      <DialogFooter>
        <Button
          disabled={pending || list.isPending || list.isError}
          onClick={() => onSelect(parentId)}
        >
          {text.moveHere}
        </Button>
      </DialogFooter>
    </>
  );
}

function AssetPickerList({
  kind,
  onSelect,
}: Pick<AssetPickerProps, "kind" | "onSelect">) {
  const { locale } = useI18n();
  const text = assetLabels(locale);
  const [parentId, setParentId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const deferredSearch = useDeferredValue(search);
  const list = useAssets({
    parentId,
    search: deferredSearch,
    kind,
    includeFolders: true,
    offset,
    limit: ASSET_PAGE_SIZE,
  });
  const page = list.data;
  const navigate = (id: string | null) => {
    setParentId(id);
    setOffset(0);
    setSearch("");
  };
  return (
    <>
      <Input
        value={search}
        placeholder={text.search}
        aria-label={text.search}
        onChange={(event) => {
          setOffset(0);
          setSearch(event.target.value);
        }}
      />
      <AssetBreadcrumbs
        text={text}
        trail={page?.breadcrumbs ?? []}
        onNavigate={navigate}
      />
      <div className="min-h-32 flex-1 overflow-auto rounded-md border">
        <AssetListState
          text={text}
          pending={list.isPending}
          error={list.error}
          empty={
            page?.items.length === 0
              ? deferredSearch
                ? text.noResults
                : text.empty
              : undefined
          }
          onRetry={() => void list.refetch()}
        >
          {page?.items.map((entry) => (
            <button
              key={entry.id}
              type="button"
              className="hover:bg-muted flex w-full items-center gap-2 border-b px-3 py-2 text-left text-sm last:border-0"
              onClick={() =>
                entry.kind === "folder" ? navigate(entry.id) : onSelect(entry)
              }
            >
              <AssetIcon entry={entry} />
              <span className="flex-1 truncate">{entry.name}</span>
              {entry.kind === "file" && (
                <span className="text-muted-foreground text-xs">
                  {text.choose}
                </span>
              )}
            </button>
          ))}
        </AssetListState>
      </div>
      <AssetPagination
        text={text}
        offset={offset}
        total={page?.total ?? 0}
        onChange={setOffset}
      />
    </>
  );
}
