"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ChevronRight,
  Download,
  Ellipsis,
  FolderInput,
  FolderPlus,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { useDeferredValue, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  ASSET_KINDS,
  ASSET_SOURCES,
  assetMutation,
  assetQueryKey,
  assetsContentUrl,
  useAssets,
  useAssetsStatus,
  type AssetEntry,
  type AssetKind,
  type AssetSource,
} from "@/core/assets";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import {
  ASSET_PAGE_SIZE,
  AssetBreadcrumbs,
  AssetIcon,
  AssetListState,
  AssetPagination,
  assetSize,
  assetsError,
  sourceLabel,
} from "./browser";
import { assetLabels, type AssetLabels } from "./labels";
import { FolderPicker } from "./picker";
import { AssetPreview } from "./preview";
import { AssetUploadQueue, useAssetUploads } from "./upload-queue";

type UploadEntry = ReturnType<typeof useAssetUploads>["entries"][number];
type AssetAction =
  | { action: "new-folder" }
  | { action: "rename-upload"; upload: UploadEntry }
  | { action: "rename"; entry: AssetEntry }
  | { action: "move" | "trash" | "purge"; entries: AssetEntry[] };

export function AssetCenter() {
  const { user } = useAuth();
  const { locale, t } = useI18n();
  const text = assetLabels(locale);
  const status = useAssetsStatus();
  const [tab, setTab] = useState("library");

  return (
    <main className="h-full overflow-auto">
      <div className="mx-auto max-w-6xl space-y-5 px-4 py-6 md:px-8 md:py-9">
        <h1 className="text-2xl font-semibold tracking-tight">
          {t.sidebar.assets}
        </h1>
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList aria-label={t.sidebar.assets}>
            <TabsTrigger value="library">
              <Archive />
              {text.library}
            </TabsTrigger>
            <TabsTrigger value="trash">
              <Trash2 />
              {text.trash}
            </TabsTrigger>
          </TabsList>
          {["library", "trash"].map((value) => (
            <TabsContent
              key={value}
              value={value}
              forceMount
              className="pt-4 data-[state=inactive]:hidden"
            >
              {user && status.data?.available ? (
                <AssetCollection
                  key={user.id + value}
                  viewerId={user.id}
                  trash={value === "trash"}
                  visible={tab === value}
                />
              ) : (
                <AssetListState
                  text={text}
                  pending={Boolean(user) && status.isPending}
                  error={status.error}
                  empty={text.storageDisabled}
                  onRetry={() => void status.refetch()}
                />
              )}
            </TabsContent>
          ))}
        </Tabs>
      </div>
    </main>
  );
}

function AssetCollection({
  viewerId,
  trash,
  visible,
}: {
  viewerId: string;
  trash: boolean;
  visible: boolean;
}) {
  const { locale } = useI18n();
  const text = assetLabels(locale);
  const client = useQueryClient();
  const [parentId, setParentId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [kind, setKind] = useState<AssetKind>();
  const [source, setSource] = useState<AssetSource>();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [dialog, setDialog] = useState<AssetAction>();
  const [preview, setPreview] = useState<AssetEntry>();
  const [feedback, setFeedback] = useState<{
    message: string;
    error: boolean;
  }>();
  const [dragging, setDragging] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const deferredSearch = useDeferredValue(search);
  const list = useAssets(
    {
      parentId,
      search: deferredSearch,
      kind,
      source,
      trash,
      offset,
      limit: ASSET_PAGE_SIZE,
    },
    visible,
  );
  const page = list.data;
  const rows = page?.items ?? [];
  const selectedEntries = rows.filter((entry) => selected.has(entry.id));
  const allSelected =
    rows.length > 0 && rows.every((entry) => selected.has(entry.id));
  const refresh = () => {
    void client.invalidateQueries({
      queryKey: [...assetQueryKey(viewerId), "list"],
    });
  };
  const uploads = useAssetUploads(refresh);
  const restore = useRef<AbortController | null>(null);
  useEffect(() => () => restore.current?.abort(), []);

  function navigate(id: string | null) {
    setParentId(id);
    setSearch("");
    setOffset(0);
    setSelected(new Set());
    setFeedback(undefined);
  }

  function changeFilter(change: () => void) {
    change();
    setOffset(0);
    setSelected(new Set());
  }

  function toggleEntry(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }

  async function restoreEntry(entry: AssetEntry) {
    if (restore.current) return;
    const request = new AbortController();
    restore.current = request;
    setRestoring(true);
    setFeedback(undefined);
    try {
      await assetMutation(
        "/" + entry.id + "/restore",
        "POST",
        undefined,
        request.signal,
      );
      if (request.signal.aborted) return;
      setFeedback({ message: text.success, error: false });
      setSelected(new Set());
      refresh();
    } catch (error) {
      if (!request.signal.aborted)
        setFeedback({
          message: entry.name + " · " + assetsError(error, text),
          error: true,
        });
    } finally {
      restore.current = null;
      if (!request.signal.aborted) setRestoring(false);
    }
  }

  return (
    <section
      className="space-y-3"
      onDragOver={(event) => {
        if (trash || !event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (
          !(event.relatedTarget instanceof Node) ||
          !event.currentTarget.contains(event.relatedTarget)
        )
          setDragging(false);
      }}
      onDrop={(event) => {
        if (trash || !event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        setDragging(false);
        void uploads.add(event.dataTransfer.files, parentId);
      }}
    >
      {!trash && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <AssetBreadcrumbs
            text={text}
            trail={page?.breadcrumbs ?? []}
            onNavigate={navigate}
          />
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setDialog({ action: "new-folder" })}
            >
              <FolderPlus />
              {text.newFolder}
            </Button>
            <Button size="sm" onClick={() => fileInput.current?.click()}>
              <Upload />
              {text.upload}
            </Button>
            <input
              ref={fileInput}
              type="file"
              multiple
              className="hidden"
              aria-label={text.upload}
              onChange={(event) => {
                const input = event.currentTarget;
                if (input.files?.length)
                  void uploads.add(input.files, parentId);
                input.value = "";
              }}
            />
          </div>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-44 flex-1">
          <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
          <Input
            className="pl-9"
            value={search}
            aria-label={text.search}
            placeholder={text.search}
            onChange={(event) =>
              changeFilter(() => setSearch(event.target.value))
            }
          />
        </div>
        <select
          aria-label={text.type}
          value={kind ?? ""}
          className="bg-background h-9 rounded-md border px-3 text-sm"
          onChange={(event) =>
            changeFilter(() =>
              setKind(
                (event.target.value || undefined) as AssetKind | undefined,
              ),
            )
          }
        >
          <option value="">{text.allTypes}</option>
          {ASSET_KINDS.map((kind) => (
            <option key={kind} value={kind}>
              {text[kind]}
            </option>
          ))}
        </select>
        <select
          aria-label={text.source}
          value={source ?? ""}
          className="bg-background h-9 rounded-md border px-3 text-sm"
          onChange={(event) =>
            changeFilter(() =>
              setSource(
                (event.target.value || undefined) as AssetSource | undefined,
              ),
            )
          }
        >
          <option value="">{text.allSources}</option>
          {ASSET_SOURCES.map((source) => (
            <option key={source} value={source}>
              {sourceLabel(source, text)}
            </option>
          ))}
        </select>
      </div>
      {selectedEntries.length > 0 && (
        <div className="bg-muted/60 flex flex-wrap items-center gap-2 rounded-lg px-3 py-2 text-sm">
          <span className="mr-auto">
            {selectedEntries.length} {text.selected}
          </span>
          {!trash && (
            <Button
              variant="outline"
              size="sm"
              onClick={() =>
                setDialog({ action: "move", entries: selectedEntries })
              }
            >
              <FolderInput />
              {text.move}
            </Button>
          )}
          <Button
            variant={trash ? "destructive" : "outline"}
            size="sm"
            onClick={() =>
              setDialog({
                action: trash ? "purge" : "trash",
                entries: selectedEntries,
              })
            }
          >
            <Trash2 />
            {trash ? text.purge : text.recycle}
          </Button>
        </div>
      )}
      {feedback && (
        <p
          role={feedback.error ? "alert" : "status"}
          className={cn(
            "rounded-md border px-3 py-2 text-sm",
            feedback.error && "text-destructive",
          )}
        >
          {feedback.message}
        </p>
      )}
      {!trash && (
        <AssetUploadQueue
          uploads={uploads}
          text={text}
          onRename={(upload) => setDialog({ action: "rename-upload", upload })}
        />
      )}
      <div
        className={cn(
          "bg-card relative overflow-x-auto rounded-lg border",
          dragging && "border-primary",
        )}
      >
        {dragging && (
          <div className="bg-background/90 pointer-events-none absolute inset-0 z-10 flex min-h-28 items-center justify-center gap-2 rounded-lg border-2 border-dashed text-sm font-medium">
            <Upload className="size-4" />
            {text.drop}
          </div>
        )}
        <AssetListState
          text={text}
          pending={list.isPending}
          error={list.error}
          onRetry={() => void list.refetch()}
          empty={
            rows.length === 0
              ? deferredSearch || kind || source
                ? text.noResults
                : trash
                  ? text.emptyTrash
                  : text.empty
              : undefined
          }
        >
          <table className="w-full min-w-[30rem] table-fixed text-sm">
            <thead className="bg-muted/50 text-muted-foreground border-b text-xs">
              <tr>
                <th className="w-11 px-3 py-2 text-left">
                  <input
                    type="checkbox"
                    aria-label={text.everything}
                    checked={allSelected}
                    onChange={() =>
                      setSelected(
                        allSelected
                          ? new Set()
                          : new Set(rows.map((entry) => entry.id)),
                      )
                    }
                  />
                </th>
                <th className="py-2 text-left font-medium">{text.name}</th>
                <th className="hidden w-32 px-2 text-left font-medium sm:table-cell">
                  {text.source}
                </th>
                <th className="w-24 px-2 text-right font-medium">
                  {text.size}
                </th>
                <th className="hidden w-32 px-2 text-right font-medium md:table-cell">
                  {text.updated}
                </th>
                <th className="w-12 px-2 text-right font-medium">
                  <span className="sr-only">{text.actions}</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((entry) => (
                <tr key={entry.id} className="hover:bg-muted/40">
                  <td className="px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label={entry.name}
                      checked={selected.has(entry.id)}
                      onChange={() => toggleEntry(entry.id)}
                    />
                  </td>
                  <td className="py-2">
                    <button
                      type="button"
                      disabled={trash}
                      title={entry.name}
                      className="hover:text-primary flex max-w-full items-center gap-2 text-left disabled:cursor-default disabled:hover:text-inherit"
                      onClick={() =>
                        entry.kind === "folder"
                          ? navigate(entry.id)
                          : setPreview(entry)
                      }
                    >
                      <AssetIcon entry={entry} />
                      <span className="truncate font-medium">{entry.name}</span>
                      {entry.state === "purging" && (
                        <span className="text-muted-foreground shrink-0 text-xs">
                          {text.deleting}
                        </span>
                      )}
                      {entry.kind === "folder" && !trash && (
                        <ChevronRight className="text-muted-foreground size-3 shrink-0" />
                      )}
                    </button>
                  </td>
                  <td className="text-muted-foreground hidden truncate px-2 text-xs sm:table-cell">
                    {entry.source ? sourceLabel(entry.source, text) : "—"}
                  </td>
                  <td className="text-muted-foreground px-2 text-right text-xs tabular-nums">
                    {assetSize(entry.size, locale)}
                  </td>
                  <td className="text-muted-foreground hidden px-2 text-right text-xs whitespace-nowrap md:table-cell">
                    {new Date(entry.updated_at).toLocaleDateString(locale)}
                  </td>
                  <td className="px-2 text-right">
                    <AssetRowMenu
                      entry={entry}
                      trash={trash}
                      text={text}
                      setDialog={setDialog}
                      restoring={restoring}
                      onRestore={() => void restoreEntry(entry)}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </AssetListState>
      </div>
      <AssetPagination
        text={text}
        offset={offset}
        total={page?.total ?? 0}
        onChange={(next) => {
          setOffset(next);
          setSelected(new Set());
        }}
      />
      {list.isError && parentId && (
        <Button variant="outline" onClick={() => navigate(null)}>
          {text.rootFallback}
        </Button>
      )}
      {dialog && visible && (
        <AssetActionDialog
          action={dialog}
          parentId={parentId}
          text={text}
          onClose={() => setDialog(undefined)}
          onChange={() => {
            setSelected(new Set());
            refresh();
          }}
          onUploadRename={(entry, name) => {
            void uploads.retry(entry, name);
          }}
        />
      )}
      {preview && visible && (
        <AssetPreview entry={preview} onClose={() => setPreview(undefined)} />
      )}
    </section>
  );
}

function AssetRowMenu({
  entry,
  trash,
  text,
  setDialog,
  restoring,
  onRestore,
}: {
  entry: AssetEntry;
  trash: boolean;
  text: AssetLabels;
  setDialog: (action: AssetAction) => void;
  restoring: boolean;
  onRestore: () => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={entry.name + " · " + text.actions}
        >
          <Ellipsis />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {trash ? (
          <>
            {entry.state !== "purging" && (
              <DropdownMenuItem disabled={restoring} onSelect={onRestore}>
                {text.restore}
              </DropdownMenuItem>
            )}
            <DropdownMenuItem
              variant="destructive"
              onSelect={() => setDialog({ action: "purge", entries: [entry] })}
            >
              {text.purge}
            </DropdownMenuItem>
          </>
        ) : (
          <>
            {entry.kind === "file" && (
              <DropdownMenuItem asChild>
                <a href={assetsContentUrl(entry.id, true)}>
                  <Download />
                  {text.download}
                </a>
              </DropdownMenuItem>
            )}
            <DropdownMenuItem
              onSelect={() => setDialog({ action: "rename", entry })}
            >
              {text.rename}
            </DropdownMenuItem>
            <DropdownMenuItem
              onSelect={() => setDialog({ action: "move", entries: [entry] })}
            >
              {text.move}
            </DropdownMenuItem>
            <DropdownMenuItem
              variant="destructive"
              onSelect={() => setDialog({ action: "trash", entries: [entry] })}
            >
              {text.recycle}
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function AssetActionDialog({
  action,
  parentId,
  text,
  onClose,
  onChange,
  onUploadRename,
}: {
  action: AssetAction;
  parentId: string | null;
  text: AssetLabels;
  onClose: () => void;
  onChange: () => void;
  onUploadRename: (entry: UploadEntry, name: string) => void;
}) {
  const [name, setName] = useState(
    action.action === "rename"
      ? action.entry.name
      : action.action === "rename-upload"
        ? action.upload.name
        : "",
  );
  const [pending, setPending] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const request = useRef<AbortController | null>(null);
  const completed = useRef(new Set<string>());
  useEffect(() => () => request.current?.abort(), []);

  async function run(destination?: string | null) {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    const { signal } = controller;
    setPending(true);
    setErrors([]);
    let failures: string[] = [];
    try {
      if (action.action === "rename-upload") {
        onUploadRename(action.upload, name.trim());
      } else if (action.action === "new-folder") {
        await assetMutation(
          "/folders",
          "POST",
          { name: name.trim(), parent_id: parentId },
          signal,
        );
      } else if (action.action === "rename") {
        await assetMutation(
          "/" + action.entry.id,
          "PATCH",
          { name: name.trim() },
          signal,
        );
      } else {
        for (const entry of action.entries) {
          if (signal.aborted || completed.current.has(entry.id)) continue;
          try {
            const path = "/" + entry.id;
            if (action.action === "move")
              await assetMutation(
                path,
                "PATCH",
                { parent_id: destination },
                signal,
              );
            if (action.action === "trash")
              await assetMutation(path, "DELETE", undefined, signal);
            if (action.action === "purge")
              await assetMutation(
                path + "?permanent=true",
                "DELETE",
                undefined,
                signal,
              );
            completed.current.add(entry.id);
          } catch (error) {
            failures.push(entry.name + " · " + assetsError(error, text));
          }
        }
      }
    } catch (error) {
      failures = [assetsError(error, text)];
    } finally {
      request.current = null;
    }
    if (signal.aborted) return;
    setPending(false);
    if (!failures.length || completed.current.size) onChange();
    if (failures.length) setErrors(failures);
    else onClose();
  }

  const naming =
    action.action === "new-folder" ||
    action.action === "rename" ||
    action.action === "rename-upload";
  const title =
    action.action === "new-folder"
      ? text.newFolder
      : naming
        ? text.rename
        : action.action === "move"
          ? text.destination
          : action.action === "trash"
            ? text.recycle
            : text.purge;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[85dvh] flex-col">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription
            className={
              action.action === "trash" || action.action === "purge"
                ? undefined
                : "sr-only"
            }
          >
            {action.action === "trash"
              ? text.confirmRecycle
              : action.action === "purge"
                ? text.confirmPurge
                : title}
          </DialogDescription>
        </DialogHeader>
        {errors.length > 0 && (
          <ul
            role="alert"
            className="text-destructive max-h-32 space-y-1 overflow-auto text-sm"
          >
            {errors.map((error, index) => (
              <li key={index}>{error}</li>
            ))}
          </ul>
        )}
        {action.action === "move" ? (
          <FolderPicker
            excluded={new Set(action.entries.map((entry) => entry.id))}
            onSelect={(id) => void run(id)}
            pending={pending}
          />
        ) : (
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void run();
            }}
          >
            {naming && (
              <Input
                aria-label={text.name}
                value={name}
                maxLength={255}
                onChange={(event) => setName(event.target.value)}
                required
                disabled={pending}
              />
            )}
            <DialogFooter>
              <Button variant="outline" type="button" onClick={onClose}>
                {text.cancel}
              </Button>
              <Button
                type="submit"
                variant={action.action === "purge" ? "destructive" : "default"}
                disabled={pending || (naming && !name.trim())}
              >
                {naming ? text.save : title}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
