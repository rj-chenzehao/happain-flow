"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useThesisAccess } from "@/components/workspace/thesis-entry";
import { useI18n } from "@/core/i18n/hooks";
import {
  thesisBusy,
  thesisError,
  thesisJson,
  thesisRequest,
  thesisStages,
  thesisUrl,
  type ThesisArtifact,
  type ThesisProject,
} from "@/core/thesis-creator";

type Action =
  | "approve_plan"
  | "revise_plan"
  | "approve_prototype"
  | "revise_prototype"
  | "retry"
  | "clarify";
const artifactLabels: Record<string, [string, string]> = {
  "template-inventory.md": ["模板盘点", "Template inventory"],
  "development-plan.md": ["开发清单", "Development plan"],
  "database-dictionary.md": ["数据字典", "Data dictionary"],
  "migration.sql": ["增量 SQL", "SQL migration"],
  "design-prompt.md": ["原型提示词", "Prototype brief"],
  "prototype.html": ["交互原型", "Interactive prototype"],
  "delivery.md": ["交付报告", "Delivery report"],
};

export default function ThesisProjectPage() {
  const { project: id } = useParams<{ project: string }>();
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const strings = zh ? 0 : 1;
  const { authorized, pending: accessPending, userId } = useThesisAccess();
  const client = useQueryClient();
  const queryKey = ["thesis", "project", userId, id];
  const base = "/projects/" + encodeURIComponent(id);
  const query = useQuery({
    queryKey,
    enabled: authorized,
    retry: false,
    queryFn: ({ signal }) =>
      thesisRequest<ThesisProject>(base, userId, { signal }),
    refetchInterval: ({ state }) =>
      thesisBusy(state.data?.stage) ? 2200 : false,
  });
  const project = query.data;
  const artifactPath = (artifact: ThesisArtifact) =>
    base +
    "/artifacts/" +
    encodeURIComponent(artifact.version) +
    "/" +
    encodeURIComponent(artifact.name);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState<unknown>();
  const [selected, setSelected] = useState<{
    project: string;
    artifact: ThesisArtifact;
  }>();
  const request = useRef<{ fingerprint: string; id: string } | null>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), [id, userId]);

  async function decide(action: Action) {
    if (!project || controller.current) return;
    const needsFeedback =
      action === "revise_plan" ||
      action === "revise_prototype" ||
      action === "clarify";
    if (needsFeedback && !feedback.trim()) {
      setError(new Error("thesis_feedback_required"));
      return;
    }
    const body = {
      action,
      revision: project.revision,
      ...(needsFeedback ? { feedback: feedback.trim() } : {}),
    };
    const fingerprint = JSON.stringify({ id, userId, ...body });
    if (request.current?.fingerprint !== fingerprint)
      request.current = { fingerprint, id: crypto.randomUUID() };
    const operation = new AbortController();
    controller.current = operation;
    setBusy(true);
    setError(undefined);
    try {
      await client.cancelQueries({ queryKey });
      const updated = await thesisRequest<ThesisProject>(
        base + "/decisions",
        userId,
        {
          ...thesisJson({ ...body, request_id: request.current.id }),
          signal: operation.signal,
        },
      );
      if (operation.signal.aborted) return;
      client.setQueryData<ThesisProject>(queryKey, (cached) =>
        cached && cached.revision > updated.revision ? cached : updated,
      );
      setFeedback("");
      await client.invalidateQueries({ queryKey });
    } catch (cause) {
      if (!operation.signal.aborted) {
        setError(cause);
        await client.invalidateQueries({ queryKey });
      }
    } finally {
      controller.current = null;
      if (!operation.signal.aborted) setBusy(false);
    }
  }

  const selectedArtifact =
    selected?.project === id ? selected.artifact : undefined;
  const preview =
    selectedArtifact?.name === "prototype.html"
      ? selectedArtifact
      : project?.artifacts.find(
          (artifact) =>
            artifact.name === "prototype.html" &&
            artifact.version === project.prototype_version,
        );
  const currentVersions = new Set([
    project?.version,
    project?.prototype_version,
    "delivery-1",
  ]);
  const currentArtifact = (artifact: ThesisArtifact) =>
    currentVersions.has(artifact.version);

  function artifactsList(artifacts: ThesisArtifact[]) {
    return (
      <ul className="divide-y">
        {artifacts.map((artifact) => {
          const label =
            artifactLabels[artifact.name]?.[strings] ?? artifact.name;
          const url = thesisUrl(artifactPath(artifact));
          return (
            <li
              key={artifact.version + "/" + artifact.name}
              className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm"
            >
              <span>
                {label}{" "}
                <span className="text-muted-foreground">
                  · {artifact.version}
                </span>
              </span>
              <div className="flex gap-3">
                {artifact.name === "prototype.html" ? (
                  <button
                    className="underline underline-offset-2"
                    type="button"
                    onClick={() => setSelected({ project: id, artifact })}
                  >
                    {zh ? "预览" : "Preview"}
                  </button>
                ) : (
                  <a
                    className="underline underline-offset-2"
                    href={url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {zh ? "打开" : "Open"}
                  </a>
                )}
                <a
                  className="underline underline-offset-2"
                  href={url + "?download=true"}
                >
                  {zh ? "下载" : "Download"}
                </a>
              </div>
            </li>
          );
        })}
      </ul>
    );
  }

  return (
    <main className="h-full overflow-y-auto p-6 sm:p-8">
      <div className="mx-auto max-w-5xl space-y-6">
        <Link
          href="/workspace/thesis-creator"
          className="text-muted-foreground text-sm underline underline-offset-2"
        >
          {zh ? "所有毕设项目" : "All thesis projects"}
        </Link>
        {(accessPending || (authorized && query.isPending)) && (
          <p role="status">{zh ? "正在加载" : "Loading"}</p>
        )}
        {!accessPending && !authorized && (
          <p role="alert">
            {thesisError(new Error("thesis_access_denied"), zh)}
          </p>
        )}
        {query.isError && (
          <p role="alert" className="text-destructive">
            {thesisError(query.error, zh)}
          </p>
        )}
        {authorized && project && (
          <>
            <header className="space-y-2">
              <h1 className="text-2xl font-semibold">{project.title}</h1>
              <p className="text-muted-foreground text-sm">
                {project.template_name} · {thesisStages[project.stage][strings]}
              </p>
              <p className="whitespace-pre-wrap">{project.description}</p>
            </header>
            {project.artifacts.some(currentArtifact) && (
              <section className="bg-card rounded-xl border p-4">
                <h2 className="font-semibold">
                  {zh ? "当前产物" : "Current artifacts"}
                </h2>
                {artifactsList(project.artifacts.filter(currentArtifact))}
              </section>
            )}
            {project.artifacts.some(
              (artifact) => !currentArtifact(artifact),
            ) && (
              <details className="bg-card rounded-xl border p-4">
                <summary className="cursor-pointer font-medium">
                  {zh ? "历史版本" : "Version history"}
                </summary>
                {artifactsList(
                  project.artifacts.filter(
                    (artifact) => !currentArtifact(artifact),
                  ),
                )}
              </details>
            )}
            {preview && (
              <section className="overflow-hidden rounded-xl border">
                <h2 className="bg-card p-3 text-sm font-semibold">
                  {zh ? "原型预览" : "Prototype preview"} · {preview.version}
                </h2>
                <iframe
                  key={preview.version}
                  title={zh ? "交互原型" : "Interactive prototype"}
                  sandbox="allow-scripts"
                  referrerPolicy="no-referrer"
                  src={thesisUrl(artifactPath(preview))}
                  className="h-[65vh] w-full bg-white"
                />
              </section>
            )}
            {project.stage === "prototype_review" &&
              project.prototype_version !== preview?.version && (
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setSelected(undefined)}
                >
                  {zh
                    ? "查看当前待确认原型"
                    : "View current prototype for approval"}
                </Button>
              )}
            {[
              "plan_review",
              "prototype_review",
              "needs_input",
              "failed",
            ].includes(project.stage) && (
              <section className="bg-card space-y-4 rounded-xl border p-4">
                <h2 className="font-semibold">
                  {thesisStages[project.stage][strings]}
                </h2>
                {project.clarification && (
                  <p className="whitespace-pre-wrap">{project.clarification}</p>
                )}
                {project.stage === "prototype_review" && (
                  <div className="text-muted-foreground space-y-2 text-sm">
                    <p>
                      {zh
                        ? "确认后会创建 Gitee Fork、初始化独立项目库并启动 Claude Code。构建和测试通过后交付本地代码。"
                        : "Approval forks the Gitee repository, initializes a dedicated database, and starts Claude Code. After build and tests pass, the code is delivered locally."}
                    </p>
                    <dl className="grid gap-x-4 gap-y-1 break-all sm:grid-cols-[max-content_minmax(0,1fr)]">
                      <dt>{zh ? "Gitee 目标仓库" : "Gitee destination"}</dt>
                      <dd className="font-mono">{project.fork_target}</dd>
                      <dt>
                        {zh ? "待初始化的数据库" : "Database to provision"}
                      </dt>
                      <dd className="font-mono">{project.database_name}</dd>
                    </dl>
                  </div>
                )}
                {project.stage !== "failed" && (
                  <label className="block space-y-2 text-sm">
                    <span>
                      {zh ? "修改意见或补充需求" : "Feedback or clarification"}
                    </span>
                    <Textarea
                      value={feedback}
                      maxLength={8000}
                      onChange={(event) => setFeedback(event.target.value)}
                      rows={3}
                    />
                  </label>
                )}
                {(error != null || project.error) && (
                  <p role="alert" className="text-destructive text-sm">
                    {thesisError(error ?? new Error(project.error!), zh)}
                  </p>
                )}
                <div className="flex flex-wrap gap-2">
                  {project.stage === "plan_review" && (
                    <>
                      <Button
                        disabled={busy}
                        onClick={() => void decide("approve_plan")}
                      >
                        {zh
                          ? "确认清单和 SQL，生成原型"
                          : "Approve plan and SQL, generate prototype"}
                      </Button>
                      <Button
                        disabled={busy || !feedback.trim()}
                        variant="outline"
                        onClick={() => void decide("revise_plan")}
                      >
                        {zh ? "修改开发清单" : "Revise development plan"}
                      </Button>
                    </>
                  )}
                  {project.stage === "prototype_review" && (
                    <>
                      <Button
                        disabled={
                          busy || preview?.version !== project.prototype_version
                        }
                        onClick={() => void decide("approve_prototype")}
                      >
                        {zh
                          ? "确认原型并开始开发"
                          : "Approve prototype and start development"}
                      </Button>
                      <Button
                        disabled={busy || !feedback.trim()}
                        variant="outline"
                        onClick={() => void decide("revise_prototype")}
                      >
                        {zh ? "修改视觉" : "Revise visuals"}
                      </Button>
                      <Button
                        disabled={busy || !feedback.trim()}
                        variant="outline"
                        onClick={() => void decide("revise_plan")}
                      >
                        {zh
                          ? "修改功能与交互"
                          : "Revise features and interactions"}
                      </Button>
                    </>
                  )}
                  {project.stage === "needs_input" && (
                    <Button
                      disabled={busy || !feedback.trim()}
                      onClick={() => void decide("clarify")}
                    >
                      {zh ? "提交补充需求" : "Submit clarification"}
                    </Button>
                  )}
                  {project.stage === "failed" && (
                    <Button
                      disabled={busy}
                      onClick={() => void decide("retry")}
                    >
                      {zh ? "重试失败步骤" : "Retry failed step"}
                    </Button>
                  )}
                </div>
              </section>
            )}
            <section className="bg-card space-y-3 rounded-xl border p-4">
              <h2 className="font-semibold">
                {zh ? "项目环境" : "Project environment"}
              </h2>
              <dl className="space-y-2 text-sm">
                <div>
                  <dt className="text-muted-foreground">
                    {zh ? "Gitee 仓库" : "Gitee repository"}
                  </dt>
                  <dd className="break-all">
                    {project.fork_url ? (
                      <a
                        href={project.fork_url}
                        target="_blank"
                        rel="noreferrer"
                        className="underline"
                      >
                        {project.fork_url}
                      </a>
                    ) : (
                      project.fork_target
                    )}
                    {project.visibility && " · " + project.visibility}
                  </dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">
                    {zh ? "模板版本" : "Template commit"}
                  </dt>
                  <dd className="font-mono break-all">{project.commit}</dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">PostgreSQL</dt>
                  <dd className="font-mono break-all">
                    {project.database_name}
                  </dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">
                    {zh ? "本地分支" : "Local branch"}
                  </dt>
                  <dd className="font-mono break-all">{project.branch}</dd>
                </div>
                {project.workspace && (
                  <div>
                    <dt className="text-muted-foreground">
                      {zh ? "本地工作目录" : "Local workspace"}
                    </dt>
                    <dd className="font-mono break-all">{project.workspace}</dd>
                  </div>
                )}
              </dl>
            </section>
            {project.verification && (
              <section className="bg-card space-y-3 rounded-xl border p-4">
                <h2 className="font-semibold">
                  {zh ? "构建与测试" : "Build and tests"} ·{" "}
                  {project.verification.passed
                    ? zh
                      ? "通过"
                      : "Passed"
                    : zh
                      ? "失败"
                      : "Failed"}
                </h2>
                {project.verification.commands.map((command, index) => (
                  <details key={index} className="text-sm">
                    <summary className="cursor-pointer break-all">
                      {command.label} · {zh ? "退出码" : "Exit code"}{" "}
                      {command.exit_code}
                    </summary>
                    {command.output && (
                      <pre className="bg-muted mt-2 max-h-72 overflow-auto rounded-md p-3 break-all whitespace-pre-wrap">
                        {command.output}
                      </pre>
                    )}
                  </details>
                ))}
                {!!project.verification.changes?.length && (
                  <details className="text-sm">
                    <summary className="cursor-pointer">
                      {zh ? "变更文件" : "Changed files"}
                    </summary>
                    <ul className="mt-2 space-y-1 font-mono break-all">
                      {project.verification.changes.map((change) => (
                        <li key={change}>{change}</li>
                      ))}
                    </ul>
                  </details>
                )}
              </section>
            )}
            {project.progress.length > 0 && (
              <section className="space-y-2">
                <h2 className="font-semibold">
                  {zh ? "执行记录" : "Progress"}
                </h2>
                <ol className="text-muted-foreground list-inside list-decimal space-y-1 text-sm">
                  {project.progress.map((line, index) => (
                    <li key={index}>{line}</li>
                  ))}
                </ol>
              </section>
            )}
          </>
        )}
      </div>
    </main>
  );
}
