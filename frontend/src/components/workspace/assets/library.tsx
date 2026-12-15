"use client";

import {
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  ChevronRightIcon,
  DownloadIcon,
  FileIcon,
  FolderIcon,
  FolderPlusIcon,
  Grid2X2Icon,
  ImageIcon,
  ListIcon,
  MusicIcon,
  SearchIcon,
  Trash2Icon,
  UploadIcon,
  VideoIcon,
} from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useDeferredValue, useRef, useState } from "react";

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
import {
  type AssetEntry,
  type AssetStatus,
  type KnowledgeBase,
  assetCategory,
  assetJson,
  assetMessage,
  assetRequest,
  assetSize,
  assetUrl,
  listAssets,
} from "@/core/assets";
import { cn } from "@/lib/utils";

import { AssetPreview } from "./preview";
import { AssetUploads } from "./upload-panel";

type ImportResult = {
  id: string;
  name: string;
  receipt?: { document_id: string; state: string };
  error?: string;
  uncertain?: boolean;
};

const importStates: Record<string, [string, string]> = {
  pending: ["等待解析", "Queued"],
  processing: ["正在解析", "Parsing"],
  finalizing: ["正在建立索引", "Indexing"],
  completed: ["解析完成", "Completed"],
  failed: [
    "解析失败，请在 WeKnora 查看原因",
    "Parsing failed. See details in WeKnora",
  ],
  cancelled: ["解析已取消", "Cancelled"],
  deleting: ["正在删除", "Deleting"],
};
const importActive = new Set([
  "pending",
  "processing",
  "finalizing",
  "unknown",
]);

type DialogAction =
  | "folder"
  | "rename"
  | "move"
  | "trash"
  | "restore"
  | "import";
const previewImage = /\.(png|jpe?g|gif|webp|avif|bmp|ico)$/i;

export function EntryIcon({ entry }: { entry: AssetEntry }) {
  const category = assetCategory(entry.name);
  const Icon =
    entry.kind === "folder"
      ? FolderIcon
      : category === "image"
        ? ImageIcon
        : category === "video"
          ? VideoIcon
          : category === "audio"
            ? MusicIcon
            : FileIcon;
  return <Icon className="size-5 shrink-0" />;
}

export function AssetLibraryPanel({
  status,
  viewer,
  zh,
}: {
  status: AssetStatus;
  viewer: string;
  zh: boolean;
}) {
  const router = useRouter();
  const path = usePathname();
  const url = useSearchParams();
  const parent = url.get("folder") ?? "";
  const current = url.get("file");
  const trash = url.get("trash") === "1";
  const [search, setSearch] = useState("");
  const deferred = useDeferredValue(search.trim());
  const [layout, setLayout] = useState<"list" | "grid">("grid");
  const [category, setCategory] = useState("");
  const [sort, setSort] = useState("name");
  const [selection, setSelection] = useState<string[]>([]);
  const [dialog, setDialog] = useState<DialogAction>();
  const [label, setLabel] = useState("");
  const [target, setTarget] = useState("");
  const [incoming, setIncoming] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [importResults, setImportResults] = useState<ImportResult[]>([]);
  const importStatuses = useQueries({
    queries: importResults.map(({ receipt }) => ({
      queryKey: ["assets", "weknora-document", viewer, receipt?.document_id],
      enabled: dialog === "import" && Boolean(receipt),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        assetRequest<{ document_id: string; state: string }>(
          "/weknora/documents/" +
            encodeURIComponent(receipt?.document_id ?? ""),
          { signal },
        ),
      retry: false,
      refetchInterval: (query: {
        state: { status: string; data?: { state: string } };
      }) =>
        query.state.status !== "error" &&
        importActive.has(query.state.data?.state ?? receipt?.state ?? "unknown")
          ? 2500
          : false,
    })),
  });
  const uploadInput = useRef<HTMLInputElement>(null);
  const queryClient = useQueryClient();
  const listing = useInfiniteQuery({
    queryKey: ["assets", "entries", viewer, parent, trash, deferred],
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) =>
      listAssets(
        { parent, q: trash ? "" : deferred, trash, offset: pageParam },
        signal,
      ),
    getNextPageParam: (page) => page.next ?? undefined,
    retry: false,
  });
  const rows = listing.data?.pages.flatMap((page) => page.items) ?? [];
  const breadcrumbs = listing.data?.pages[0]?.breadcrumbs ?? [];
  const file = useQuery({
    queryKey: ["assets", "entry", viewer, current],
    enabled: !!current && !trash,
    queryFn: ({ signal }) =>
      assetRequest<AssetEntry>("/entries/" + current, { signal }),
    retry: false,
  });
  const visible = rows
    .filter(
      (entry) =>
        !category ||
        entry.kind === "folder" ||
        assetCategory(entry.name) === category,
    )
    .sort((a, b) => {
      if (a.kind !== b.kind) return a.kind === "folder" ? -1 : 1;
      if (sort === "recent")
        return b.updated - a.updated || a.name.localeCompare(b.name);
      if (sort === "size")
        return b.size - a.size || a.name.localeCompare(b.name);
      return a.name.localeCompare(b.name, zh ? "zh-CN" : "en", {
        numeric: true,
      });
    });
  const selected = rows.filter((entry) => selection.includes(entry.id));
  const folders = useInfiniteQuery({
    queryKey: ["assets", "entries", viewer, "move", target],
    enabled: dialog === "move",
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) =>
      listAssets({ parent: target, offset: pageParam }, signal),
    getNextPageParam: (page) => page.next ?? undefined,
    retry: false,
  });
  const bases = useQuery({
    queryKey: ["assets", "weknora-bases", viewer],
    enabled: dialog === "import",
    queryFn: ({ signal }) =>
      assetRequest<KnowledgeBase[]>("/weknora/bases", { signal }),
    retry: false,
  });
  const action = useMutation({
    mutationFn: async () => {
      if (dialog === "folder")
        return assetRequest(
          "/folders",
          assetJson("POST", { name: label, parent }),
        );
      if (dialog === "import") {
        const results: typeof importResults = [];
        const previouslySubmitted = new Set(
          importResults
            .filter(
              (result) => Boolean(result.receipt) || result.uncertain === true,
            )
            .map((result) => result.id),
        );
        for (const entry of selected.filter(
          (item) => !previouslySubmitted.has(item.id),
        )) {
          try {
            const response = await assetRequest<{
              document_id: string;
              state: string;
            }>(
              "/entries/" + entry.id + "/weknora/" + encodeURIComponent(target),
              assetJson("POST", {}),
            );
            results.push({ id: entry.id, name: entry.name, receipt: response });
          } catch (error) {
            results.push({
              id: entry.id,
              name: entry.name,
              error: assetMessage(error, zh),
              uncertain:
                !(error instanceof Error) ||
                ["weknora_import_uncertain", "request_failed"].includes(
                  error.message,
                ) ||
                error instanceof TypeError,
            });
          }
          const updated = new Set(results.map(({ id }) => id));
          setImportResults([
            ...importResults.filter(({ id }) => !updated.has(id)),
            ...results,
          ]);
        }
        return;
      }
      return assetRequest(
        "/entries/operations",
        assetJson("POST", {
          ids: selection,
          operation: dialog,
          name: dialog === "rename" ? label : undefined,
          parent: dialog === "move" ? target : undefined,
        }),
      );
    },
    onSuccess: async () => {
      if (dialog === "import") return;
      setDialog(undefined);
      setSelection([]);
      await queryClient.invalidateQueries({
        queryKey: ["assets", "entries", viewer],
      });
    },
  });

  function navigate(patch: Record<string, string | null>) {
    const params = new URLSearchParams(url.toString());
    for (const [key, value] of Object.entries(patch)) {
      if (value) params.set(key, value);
      else params.delete(key);
    }
    const query = params.toString();
    router.replace(path + (query ? "?" + query : ""), { scroll: false });
  }
  function openFolder(id: string) {
    setSearch("");
    setSelection([]);
    navigate({ folder: id, file: null, trash: null });
  }
  function toggle(id: string) {
    setSelection((old) =>
      old.includes(id) ? old.filter((item) => item !== id) : [...old, id],
    );
  }
  function showDialog(next: DialogAction) {
    action.reset();
    setLabel(next === "rename" ? (selected[0]?.name ?? "") : "");
    setTarget("");
    setImportResults([]);
    setDialog(next);
  }
  function selectTrash() {
    setSearch("");
    setCategory("");
    setSelection([]);
    navigate({ folder: null, file: null, trash: trash ? null : "1" });
  }
  const captions: Record<DialogAction, string> = {
    folder: zh ? "新建文件夹" : "New folder",
    rename: zh ? "重命名" : "Rename",
    move: zh ? "移动到" : "Move to",
    trash: zh ? "移入回收站" : "Move to trash",
    restore: zh ? "恢复" : "Restore",
    import: zh ? "导入知识库" : "Import to knowledge base",
  };
  const targetFolder = folders.data?.pages[0]?.breadcrumbs.at(-1);
  return (
    <div
      className={cn(
        "bg-card/60 flex min-h-[55vh] flex-col gap-4 rounded-xl border p-4 sm:p-5",
        dragging && "ring-ring ring-2",
      )}
      onDragOver={(event) => {
        if (trash || !event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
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
        setDragging(false);
        if (trash) return;
        event.preventDefault();
        setIncoming(Array.from(event.dataTransfer.files));
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-1 text-sm">
          <Button size="sm" variant="ghost" onClick={() => openFolder("")}>
            <FolderIcon />
            {zh ? "全部素材" : "All assets"}
          </Button>
          {trash ? (
            <>
              <ChevronRightIcon className="text-muted-foreground size-3" />
              <span>{zh ? "回收站" : "Trash"}</span>
            </>
          ) : (
            breadcrumbs.map((part) => (
              <span className="flex items-center gap-1" key={part.id}>
                <ChevronRightIcon className="text-muted-foreground size-3" />
                <Button
                  size="sm"
                  variant="ghost"
                  className="max-w-40 truncate"
                  onClick={() => openFolder(part.id)}
                >
                  {part.name}
                </Button>
              </span>
            ))
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="ghost" onClick={selectTrash}>
            {trash ? <ArrowLeftIcon /> : <Trash2Icon />}
            {trash
              ? zh
                ? "返回素材"
                : "Back to assets"
              : zh
                ? "回收站"
                : "Trash"}
          </Button>
          {!trash && (
            <>
              <Button
                size="sm"
                variant="outline"
                onClick={() => showDialog("folder")}
              >
                <FolderPlusIcon />
                {captions.folder}
              </Button>
              <Button size="sm" onClick={() => uploadInput.current?.click()}>
                <UploadIcon />
                {zh ? "上传文件" : "Upload files"}
              </Button>
            </>
          )}
        </div>
      </div>
      <AssetUploads
        status={status}
        parent={parent}
        viewer={viewer}
        incoming={incoming}
        clearIncoming={() => setIncoming([])}
        inputRef={uploadInput}
        zh={zh}
      />
      <div className="flex flex-wrap items-center gap-2 border-b pb-4">
        {!trash && (
          <div className="relative min-w-40 flex-1 sm:max-w-72">
            <SearchIcon className="text-muted-foreground absolute start-3 top-2.5 size-4" />
            <Input
              className="ps-9"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setSelection([]);
              }}
              placeholder={zh ? "搜索素材名称" : "Search asset names"}
              aria-label={zh ? "搜索素材名称" : "Search asset names"}
            />
          </div>
        )}
        <select
          className="border-input bg-background h-9 rounded-md border px-2 text-sm"
          aria-label={zh ? "文件类型" : "File type"}
          value={category}
          onChange={(event) => setCategory(event.target.value)}
        >
          <option value="">{zh ? "全部类型" : "All types"}</option>
          <option value="image">{zh ? "图片" : "Images"}</option>
          <option value="video">{zh ? "视频" : "Video"}</option>
          <option value="audio">{zh ? "音频" : "Audio"}</option>
          <option value="document">{zh ? "文档" : "Documents"}</option>
          <option value="other">{zh ? "其他" : "Other"}</option>
        </select>
        <select
          className="border-input bg-background h-9 rounded-md border px-2 text-sm"
          value={sort}
          onChange={(event) => setSort(event.target.value)}
          aria-label={zh ? "排序" : "Sort"}
        >
          <option value="name">{zh ? "名称排序" : "By name"}</option>
          <option value="recent">{zh ? "最近更新" : "Recently updated"}</option>
          <option value="size">{zh ? "文件大小" : "By size"}</option>
        </select>
        <div className="ms-auto flex items-center gap-1">
          <Button
            size="icon-sm"
            variant={layout === "grid" ? "secondary" : "ghost"}
            aria-label={zh ? "网格视图" : "Grid view"}
            aria-pressed={layout === "grid"}
            onClick={() => setLayout("grid")}
          >
            <Grid2X2Icon />
          </Button>
          <Button
            size="icon-sm"
            variant={layout === "list" ? "secondary" : "ghost"}
            aria-label={zh ? "列表视图" : "List view"}
            aria-pressed={layout === "list"}
            onClick={() => setLayout("list")}
          >
            <ListIcon />
          </Button>
        </div>
      </div>
      {selected.length > 0 && (
        <div className="bg-muted/70 flex flex-wrap items-center gap-2 rounded-lg px-3 py-2 text-sm">
          <span className="me-1">
            {zh ? "已选 " : "Selected "}
            {selected.length}
          </span>
          {trash ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() => showDialog("restore")}
            >
              {captions.restore}
            </Button>
          ) : (
            <>
              {selected.length === 1 && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => showDialog("rename")}
                >
                  {captions.rename}
                </Button>
              )}
              <Button
                size="sm"
                variant="outline"
                onClick={() => showDialog("move")}
              >
                {captions.move}
              </Button>
              {selected.every((item) => item.kind === "file") && (
                <>
                  {status.weknora_configured && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => showDialog("import")}
                    >
                      {captions.import}
                    </Button>
                  )}
                  <Button size="sm" variant="outline" asChild>
                    <a
                      href={assetUrl(
                        selected.length === 1 && selected[0]
                          ? "/entries/" +
                              selected[0].id +
                              "/content?download=true"
                          : "/download?" +
                              new URLSearchParams(
                                selected.map(({ id }) => ["ids", id]),
                              ).toString(),
                      )}
                    >
                      <DownloadIcon />
                      {selected.length > 1
                        ? zh
                          ? "下载 ZIP"
                          : "Download ZIP"
                        : zh
                          ? "下载"
                          : "Download"}
                    </a>
                  </Button>
                </>
              )}
              <Button
                size="sm"
                variant="ghost"
                onClick={() => showDialog("trash")}
              >
                {captions.trash}
              </Button>
            </>
          )}
          <Button
            size="sm"
            variant="ghost"
            className="ms-auto"
            onClick={() => setSelection([])}
          >
            {zh ? "取消选择" : "Clear selection"}
          </Button>
        </div>
      )}
      {listing.isPending ? (
        <p className="text-muted-foreground p-4 text-sm">
          {zh ? "正在加载素材…" : "Loading assets…"}
        </p>
      ) : listing.isError ? (
        <div className="flex items-center gap-3 p-4 text-sm" role="alert">
          {assetMessage(listing.error, zh)}
          <Button
            size="sm"
            variant="outline"
            onClick={() => (parent ? openFolder("") : void listing.refetch())}
          >
            {parent
              ? zh
                ? "返回根目录"
                : "Back to root"
              : zh
                ? "重试"
                : "Retry"}
          </Button>
        </div>
      ) : (
        <>
          {!visible.length && (
            <div className="text-muted-foreground flex min-h-48 flex-col items-center justify-center gap-3 px-4 text-center text-sm">
              <FolderIcon className="size-8" />
              {trash
                ? zh
                  ? "回收站为空"
                  : "Trash is empty"
                : deferred || category
                  ? zh
                    ? "没有符合条件的素材"
                    : "No matching assets"
                  : zh
                    ? "将文件拖到这里，或点击上传文件"
                    : "Drop files here or choose Upload files"}
            </div>
          )}
          <ul
            className={
              layout === "grid"
                ? "grid grid-cols-2 gap-3 sm:grid-cols-[repeat(auto-fill,minmax(155px,1fr))]"
                : "space-y-1"
            }
          >
            {visible.map((entry) => (
              <li
                key={entry.id}
                className={cn(
                  "group bg-background relative flex min-w-0 overflow-hidden rounded-lg border",
                  selection.includes(entry.id) && "ring-ring ring-1",
                  layout === "list" && "items-center",
                )}
              >
                <button
                  type="button"
                  className={cn(
                    "hover:bg-muted/45 min-w-0 flex-1 text-start",
                    layout === "list" &&
                      "flex items-center gap-3 py-2 ps-3 pe-9",
                  )}
                  onClick={() => {
                    if (trash) toggle(entry.id);
                    else if (entry.kind === "folder") openFolder(entry.id);
                    else navigate({ file: entry.id });
                  }}
                >
                  <span
                    className={cn(
                      "text-muted-foreground flex shrink-0 items-center justify-center overflow-hidden",
                      layout === "grid" ? "bg-muted/50 h-24 sm:h-28" : "size-7",
                    )}
                  >
                    {layout === "grid" &&
                    !trash &&
                    entry.kind === "file" &&
                    previewImage.test(entry.name) &&
                    entry.size < 8 * 1024 ** 2 ? (
                      <>
                        <img
                          src={assetUrl("/entries/" + entry.id + "/content")}
                          alt=""
                          loading="lazy"
                          className="size-full object-cover"
                          onError={(event) => {
                            event.currentTarget.hidden = true;
                          }}
                        />
                      </>
                    ) : (
                      <EntryIcon entry={entry} />
                    )}
                  </span>
                  <span
                    className={cn(
                      "flex min-w-0 flex-1 flex-col gap-1",
                      layout === "grid" && "px-3 pt-2 pb-3",
                    )}
                  >
                    <span
                      className="truncate text-sm font-medium"
                      title={entry.name}
                    >
                      {entry.name}
                    </span>
                    <span className="text-muted-foreground truncate text-xs">
                      {entry.kind === "folder"
                        ? zh
                          ? "文件夹"
                          : "Folder"
                        : assetSize(entry.size)}
                      {layout === "list" &&
                        " · " +
                          new Date(entry.updated * 1000).toLocaleDateString(
                            zh ? "zh-CN" : "en",
                          )}
                    </span>
                  </span>
                </button>
                <label className="bg-background absolute end-2 top-2 grid size-7 cursor-pointer place-items-center rounded-md border shadow-xs">
                  <input
                    type="checkbox"
                    className="size-4 accent-current"
                    checked={selection.includes(entry.id)}
                    onChange={() => toggle(entry.id)}
                    aria-label={(zh ? "选择 " : "Select ") + entry.name}
                  />
                </label>
              </li>
            ))}
          </ul>
          {listing.hasNextPage && (
            <Button
              variant="outline"
              size="sm"
              className="self-center"
              disabled={listing.isFetchingNextPage}
              onClick={() => void listing.fetchNextPage()}
            >
              {zh ? "加载更多" : "Load more"}
            </Button>
          )}
        </>
      )}
      <Dialog
        open={!!current && !trash}
        onOpenChange={(open) => {
          if (!open) navigate({ file: null });
        }}
      >
        <DialogContent className="max-h-[92vh] max-w-[94vw] overflow-y-auto sm:max-w-4xl">
          <DialogHeader>
            <DialogTitle className="break-all">
              {file.data?.name ?? (zh ? "文件预览" : "File preview")}
            </DialogTitle>
            <DialogDescription>
              {file.data
                ? assetSize(file.data.size)
                : file.isError
                  ? assetMessage(file.error, zh)
                  : zh
                    ? "正在加载…"
                    : "Loading…"}
            </DialogDescription>
          </DialogHeader>
          {file.data && (
            <AssetPreview
              key={file.data.id + file.data.name}
              entry={file.data}
              zh={zh}
            />
          )}
          {file.data && (
            <DialogFooter>
              <Button size="sm" variant="outline" asChild>
                <a
                  href={assetUrl(
                    "/entries/" + file.data.id + "/content?download=true",
                  )}
                >
                  <DownloadIcon />
                  {zh ? "下载原件" : "Download original"}
                </a>
              </Button>
            </DialogFooter>
          )}
        </DialogContent>
      </Dialog>
      <Dialog
        open={!!dialog}
        onOpenChange={(open) => {
          if (!open && !action.isPending) setDialog(undefined);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{dialog && captions[dialog]}</DialogTitle>
            <DialogDescription>
              {dialog === "folder"
                ? zh
                  ? "在当前目录创建文件夹"
                  : "Create a folder in the current directory"
                : (zh ? "已选 " : "Selected ") + selected.length}
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              action.mutate();
            }}
          >
            {(dialog === "folder" || dialog === "rename") && (
              <Input
                autoFocus
                required
                maxLength={255}
                aria-label={zh ? "名称" : "Name"}
                value={label}
                onChange={(event) => setLabel(event.target.value)}
              />
            )}
            {dialog === "move" && (
              <div className="max-h-52 space-y-1 overflow-auto rounded-md border p-2">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => setTarget(targetFolder?.parent ?? "")}
                >
                  <ArrowLeftIcon />
                  {targetFolder?.name ?? (zh ? "根目录" : "Root folder")}
                </Button>
                {folders.data?.pages
                  .flatMap((page) => page.items)
                  .filter(
                    (item) =>
                      item.kind === "folder" && !selection.includes(item.id),
                  )
                  .map((item) => (
                    <Button
                      key={item.id}
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="flex w-full justify-start"
                      onClick={() => setTarget(item.id)}
                    >
                      <FolderIcon />
                      <span className="truncate">{item.name}</span>
                      <ArrowRightIcon className="ms-auto" />
                    </Button>
                  ))}
                {folders.isError && (
                  <p role="alert">{assetMessage(folders.error, zh)}</p>
                )}
                {folders.hasNextPage && (
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => void folders.fetchNextPage()}
                  >
                    {zh ? "加载更多" : "Load more"}
                  </Button>
                )}
              </div>
            )}
            {dialog === "import" && (
              <>
                <select
                  className="border-input bg-background w-full rounded-md border p-2 text-sm"
                  aria-label={zh ? "目标知识库" : "Target knowledge base"}
                  value={target}
                  onChange={(event) => setTarget(event.target.value)}
                  disabled={action.isPending || importResults.length > 0}
                >
                  <option value="">
                    {zh ? "选择知识库" : "Choose a knowledge base"}
                  </option>
                  {bases.data
                    ?.filter((base) => base.type !== "faq")
                    .map((base) => (
                      <option key={base.id} value={base.id}>
                        {base.name}
                      </option>
                    ))}
                </select>
                {bases.isError && (
                  <p role="alert" className="text-destructive text-sm">
                    {assetMessage(bases.error, zh)}
                  </p>
                )}
                <div aria-live="polite" className="space-y-2">
                  {importResults.map((result, index) => {
                    const latest = importStatuses[index];
                    const state =
                      latest?.data?.state ?? result.receipt?.state ?? "unknown";
                    const translated = Object.hasOwn(importStates, state)
                      ? importStates[state]?.[zh ? 0 : 1]
                      : undefined;
                    return (
                      <p
                        key={result.id}
                        className={cn(
                          "text-sm break-words",
                          (result.error !== undefined || state === "failed") &&
                            "text-destructive",
                        )}
                      >
                        {result.name} ·{" "}
                        {result.error ??
                          translated ??
                          (zh ? "已提交给 WeKnora" : "Submitted to WeKnora")}
                        {latest?.isError &&
                          (zh
                            ? " · 状态读取失败，可在 WeKnora 查看"
                            : " · Could not refresh status. Check WeKnora")}
                      </p>
                    );
                  })}
                </div>
              </>
            )}
            {action.isError && (
              <p role="alert" className="text-destructive text-sm">
                {assetMessage(action.error, zh)}
              </p>
            )}
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setDialog(undefined)}
                disabled={action.isPending}
              >
                {importResults.length
                  ? zh
                    ? "关闭"
                    : "Close"
                  : zh
                    ? "取消"
                    : "Cancel"}
              </Button>
              {!(
                dialog === "import" &&
                importResults.length > 0 &&
                importResults.every(
                  (result) => Boolean(result.receipt) || result.uncertain === true,
                ) &&
                !action.isPending
              ) && (
                <Button
                  type="submit"
                  variant={dialog === "trash" ? "destructive" : "default"}
                  disabled={
                    action.isPending ||
                    (dialog === "import" && !target) ||
                    ((dialog === "folder" || dialog === "rename") &&
                      !label.trim())
                  }
                >
                  {action.isPending
                    ? zh
                      ? "处理中…"
                      : "Working…"
                    : dialog === "import" && importResults.length > 0
                      ? zh
                        ? "重试失败项"
                        : "Retry failed imports"
                      : dialog && captions[dialog]}
                </Button>
              )}
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
