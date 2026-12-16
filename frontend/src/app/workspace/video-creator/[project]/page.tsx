"use client";

import { useQuery } from "@tanstack/react-query";
import Image from "next/image";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { SaveToAssetsButton } from "@/components/workspace/assets/save-button";
import { useI18n } from "@/core/i18n/hooks";
import {
  videoError,
  videoJson,
  videoRequest,
  videoUrl,
  type VideoProject,
  type VideoStage,
  type VideoTask,
} from "@/core/video-creator";

const stages: Record<VideoStage, [string, string]> = {
  script: ["内容稿", "Script"],
  storyboard: ["分镜与风格", "Storyboard and style"],
  remotion: ["Remotion 开发", "Remotion development"],
  preview: ["720p 预览", "720p preview"],
  final: ["1080p 正式版", "1080p final"],
};

export default function VideoProjectPage() {
  const { project } = useParams<{ project: string }>();
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const base = `/projects/${encodeURIComponent(project)}`;
  const query = useQuery({
    queryKey: ["video-creator", "projects", project],
    queryFn: ({ signal }) => videoRequest<VideoProject>(base, { signal }),
    refetchInterval: (query) =>
      query.state.data?.tasks.some(
        (task) =>
          task.id === query.state.data?.current &&
          ["queued", "running"].includes(task.status),
      )
        ? 1500
        : false,
  });
  const data = query.data;
  const current = data?.tasks.find((task) => task.id === data.current);
  if (!data || !current)
    return (
      <div className="p-6" role={query.isError ? "alert" : "status"}>
        {query.isError
          ? videoError(query.error, zh)
          : zh
            ? "正在加载视频会话…"
            : "Loading video project…"}
      </div>
    );
  const index = data.stages.indexOf(current.stage);
  return (
    <main className="h-full overflow-y-auto p-4 sm:p-8">
      <div className="mx-auto max-w-4xl space-y-6">
        <Link
          href="/workspace/video-creator"
          className="text-muted-foreground text-sm hover:underline"
        >
          {zh ? "视频会话" : "Video projects"}
        </Link>
        <header className="space-y-2">
          <h1 className="text-2xl font-semibold">{data.theme}</h1>
          <p className="text-muted-foreground text-sm">
            {data.ratio} · {data.seconds} {zh ? "秒" : "seconds"}
          </p>
        </header>
        <ol
          className="flex flex-wrap gap-2"
          aria-label={zh ? "制作阶段" : "Production stages"}
        >
          {data.stages.map((stage) => (
            <li
              key={stage}
              aria-current={stage === current.stage ? "step" : undefined}
              className={
                stage === current.stage
                  ? "bg-primary text-primary-foreground rounded-full px-3 py-1 text-sm"
                  : "bg-muted rounded-full px-3 py-1 text-sm"
              }
            >
              {stages[stage][zh ? 0 : 1]}
            </li>
          ))}
        </ol>
        <section className="bg-card space-y-4 rounded-2xl border p-4 sm:p-6">
          <h2 className="text-lg font-medium">
            {stages[current.stage][zh ? 0 : 1]}
          </h2>
          {current.feedback && (
            <p className="text-muted-foreground text-sm">
              {zh ? "修改意见" : "Feedback"} · {current.feedback}
            </p>
          )}
          {(current.status === "running" || current.status === "queued") && (
            <p role="status">
              {zh
                ? "正在处理，完成后可在这里审阅。"
                : "Working. The deliverable will appear here."}
            </p>
          )}
          {current.error && (
            <p role="alert" className="text-destructive">
              {videoError(current.error, zh)}
            </p>
          )}
          <Deliverable task={current} base={base} zh={zh} />
          {current.stage === "final" &&
            current.status === "complete" &&
            current.output.video && (
              <SaveToAssetsButton
                path={
                  "/api/video-creator" +
                  base +
                  "/versions/" +
                  encodeURIComponent(current.id) +
                  "/archive"
                }
              />
            )}
          <Review
            key={current.id}
            current={current}
            earlier={data.stages
              .slice(0, index + 1)
              .filter((stage) => stage !== "preview" && stage !== "final")}
            base={base}
            zh={zh}
            refresh={async () => {
              await query.refetch();
            }}
          />
        </section>
        {data.tasks.some((task) => task.id !== current.id) && (
          <details className="space-y-3 rounded-2xl border p-4">
            <summary className="cursor-pointer font-medium">
              {zh ? "历史版本" : "Version history"}
            </summary>
            {[...data.tasks]
              .reverse()
              .filter((task) => task.id !== current.id)
              .map((task) => (
                <details key={task.id} className="space-y-3 border-t pt-3">
                  <summary className="cursor-pointer text-sm">
                    {stages[task.stage][zh ? 0 : 1]} · {task.id.slice(0, 8)}
                  </summary>
                  {task.feedback && (
                    <p className="text-muted-foreground text-sm">
                      {task.feedback}
                    </p>
                  )}
                  <Deliverable task={task} base={base} zh={zh} />
                </details>
              ))}
          </details>
        )}
      </div>
    </main>
  );
}

function Deliverable({
  task,
  base,
  zh,
}: {
  task: VideoTask;
  base: string;
  zh: boolean;
}) {
  const output = task.output;
  const artifact = (path: string) =>
    videoUrl(`${base}/versions/${task.id}/${path}`);
  return (
    <div className="space-y-4">
      {output.title && <h3 className="font-medium">{output.title}</h3>}
      {output.paragraphs?.map((paragraph, index) => (
        <p className="whitespace-pre-wrap" key={index}>
          {paragraph}
        </p>
      ))}
      {output.style && <p>{output.style}</p>}
      {output.confidence !== undefined && output.confidence < 0.25 && (
        <p className="text-muted-foreground text-sm">
          {zh
            ? "BGM 节拍置信度较低，请重点审阅卡点。"
            : "Beat confidence is low. Check the proposed timing."}
        </p>
      )}
      {output.shots && (
        <div className="grid gap-3 sm:grid-cols-2">
          {output.shots.map((shot, index) => (
            <figure
              key={shot.start}
              className="space-y-2 rounded-xl border p-3"
            >
              {output.frames?.[index] && (
                <a
                  href={artifact(output.frames[index])}
                  target="_blank"
                  rel="noreferrer"
                  className="block"
                >
                  <Image
                    src={artifact(output.frames[index])}
                    alt={shot.screen_text}
                    width={640}
                    height={360}
                    unoptimized
                    className="max-h-72 w-full rounded-lg bg-black/5 object-contain"
                  />
                </a>
              )}
              <figcaption className="space-y-1 text-sm">
                <p className="text-muted-foreground">
                  {shot.start}–{shot.end}s
                  {shot.accent !== null &&
                    ` · ${zh ? "重音" : "Accent"} ${shot.accent}s`}
                </p>
                <p className="font-medium">{shot.screen_text}</p>
                <p>{shot.visual}</p>
                <p className="text-muted-foreground">{shot.transition}</p>
              </figcaption>
            </figure>
          ))}
        </div>
      )}
      {output.summary && <p>{output.summary}</p>}
      {output.player && (
        <iframe
          sandbox="allow-scripts"
          className="h-[440px] w-full rounded-xl border"
          loading="lazy"
          src={artifact(output.player)}
          title={zh ? "Remotion 交互预览" : "Remotion interactive preview"}
        />
      )}
      {!!output.reuse?.length && (
        <p className="text-muted-foreground text-sm">
          {zh ? "复用组件" : "Reused components"} ·{" "}
          {output.reuse.map((item) => item.name).join(", ")}
        </p>
      )}
      {!!task.source_files.length && (
        <details>
          <summary className="cursor-pointer text-sm">
            {zh ? "工程文件" : "Project source"}
          </summary>
          <ul className="mt-2 space-y-1">
            {task.source_files
              .filter((path) => path.startsWith("src/"))
              .map((path) => (
                <li key={path}>
                  <a
                    className="text-sm underline"
                    href={artifact("input/" + path)}
                  >
                    {path}
                  </a>
                </li>
              ))}
          </ul>
        </details>
      )}
      {output.video && (
        <div className="space-y-2">
          <video
            className="max-h-[65vh] w-full rounded-xl bg-black"
            controls
            preload="metadata"
            src={artifact(output.video)}
          />
          <a
            href={artifact(output.video) + "?download=true"}
            className="text-sm underline"
          >
            {zh ? "下载 MP4" : "Download MP4"}
          </a>
        </div>
      )}
    </div>
  );
}

function Review({
  current,
  earlier,
  base,
  zh,
  refresh,
}: {
  current: VideoTask;
  earlier: VideoStage[];
  base: string;
  zh: boolean;
  refresh: () => Promise<void>;
}) {
  const [revising, setRevising] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [target, setTarget] = useState<VideoStage>(
    current.stage === "preview" || current.stage === "final"
      ? "remotion"
      : current.stage,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const request = useRef<{ key: string; fingerprint: string }>(null);
  async function send(action: "approve" | "revise" | "retry") {
    setBusy(true);
    setError(undefined);
    try {
      const payload = {
        action,
        version: current.id,
        ...(action === "revise" ? { target, feedback } : {}),
      };
      const fingerprint = JSON.stringify(payload);
      if (request.current?.fingerprint !== fingerprint)
        request.current = { key: crypto.randomUUID(), fingerprint };
      await videoRequest(
        base + "/decisions",
        videoJson({ ...payload, request: request.current.key }),
      );
      await refresh();
    } catch (cause) {
      setError(cause);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {current.status === "review" && (
          <Button disabled={busy} onClick={() => void send("approve")}>
            {current.stage === "preview"
              ? zh
                ? "确认并生成正式版"
                : "Approve and render final"
              : zh
                ? "确认并继续"
                : "Approve and continue"}
          </Button>
        )}
        {["review", "complete"].includes(current.status) && (
          <Button
            disabled={busy}
            variant="outline"
            onClick={() => setRevising(!revising)}
          >
            {zh ? "提出修改" : "Request changes"}
          </Button>
        )}
        {current.status === "failed" && (
          <Button disabled={busy} onClick={() => void send("retry")}>
            {zh ? "重试当前阶段" : "Retry stage"}
          </Button>
        )}
      </div>
      {revising && (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (feedback.trim()) void send("revise");
          }}
        >
          <label className="flex flex-wrap items-center gap-2 text-sm">
            {zh ? "修改环节" : "Revise stage"}
            <select
              disabled={busy}
              value={target}
              className="bg-background rounded-md border p-1.5"
              onChange={(event) => setTarget(event.target.value as VideoStage)}
            >
              {earlier.map((stage) => (
                <option key={stage} value={stage}>
                  {stages[stage][zh ? 0 : 1]}
                </option>
              ))}
            </select>
          </label>
          <textarea
            className="bg-background w-full rounded-md border p-2"
            required
            maxLength={4000}
            value={feedback}
            onChange={(event) => setFeedback(event.target.value)}
            placeholder={
              zh
                ? "描述需要调整的内容或时间点"
                : "Describe the change or timestamp"
            }
          />
          <Button type="submit" disabled={busy || !feedback.trim()}>
            {zh ? "提交修改意见" : "Submit feedback"}
          </Button>
        </form>
      )}
      {!!error && (
        <p role="alert" className="text-destructive text-sm">
          {videoError(error, zh)}
        </p>
      )}
    </div>
  );
}
