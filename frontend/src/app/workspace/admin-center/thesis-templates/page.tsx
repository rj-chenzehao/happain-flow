"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useThesisAccess } from "@/components/workspace/thesis-entry";
import { useI18n } from "@/core/i18n/hooks";
import {
  formText,
  thesisError,
  thesisJson,
  thesisRequest,
  type ThesisTemplate,
  type ThesisTemplateInput,
} from "@/core/thesis-creator";

const path = "/admin/templates";
const defaults: ThesisTemplateInput = {
  name: "",
  repository: "",
  branch: "main",
  postgres_version: "16",
  baseline_scripts: [],
  config_files: [],
  build_commands: [],
  test_commands: [],
  enabled: false,
};

function templateInput(template: ThesisTemplate): ThesisTemplateInput {
  return {
    name: template.name,
    repository: template.repository,
    branch: template.branch,
    postgres_version: template.postgres_version,
    baseline_scripts: template.baseline_scripts,
    config_files: template.config_files,
    build_commands: template.build_commands,
    test_commands: template.test_commands,
    enabled: template.enabled,
  };
}

function commandLines(value: string): string[][] {
  const parsed: unknown = JSON.parse(value);
  if (
    !Array.isArray(parsed) ||
    !parsed.length ||
    parsed.some(
      (line) =>
        !Array.isArray(line) ||
        !line.length ||
        line.some((arg) => typeof arg !== "string" || !arg.trim()),
    )
  ) {
    throw new Error("invalid_commands");
  }
  return parsed;
}

export default function ThesisTemplatesPage() {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const { authorized, userId } = useThesisAccess();
  const client = useQueryClient();
  const key = ["thesis", "admin-templates", userId];
  const query = useQuery({
    queryKey: key,
    enabled: authorized,
    retry: false,
    queryFn: ({ signal }) =>
      thesisRequest<{ items: ThesisTemplate[] }>(path, userId, { signal }),
  });
  const [editing, setEditing] = useState<ThesisTemplate | "new" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const operation = useRef<AbortController | null>(null);
  useEffect(() => () => operation.current?.abort(), [userId]);

  async function write(relative: string, request: RequestInit, close = false) {
    if (operation.current) return;
    const controller = new AbortController();
    operation.current = controller;
    setError(undefined);
    setBusy(true);
    try {
      await thesisRequest<ThesisTemplate>(path + relative, userId, {
        ...request,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      if (close) setEditing(null);
      await Promise.all([
        client.invalidateQueries({ queryKey: key }),
        client.invalidateQueries({ queryKey: ["thesis", "templates", userId] }),
      ]);
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause);
    } finally {
      operation.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const active = editing && editing !== "new" ? editing : null;
    const lines = (name: string) =>
      formText(form, name)
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);
    let build: string[][];
    let test: string[][];
    try {
      build = commandLines(formText(form, "build_commands"));
      test = commandLines(formText(form, "test_commands"));
    } catch {
      setError(new Error("invalid_commands"));
      return;
    }
    const body: ThesisTemplateInput = {
      name: formText(form, "name"),
      repository: formText(form, "repository"),
      branch: formText(form, "branch"),
      postgres_version: formText(form, "postgres_version"),
      baseline_scripts: lines("baseline_scripts"),
      config_files: lines("config_files"),
      build_commands: build,
      test_commands: test,
      enabled: active?.enabled ?? false,
    };
    void write(
      active ? "/" + active.id : "",
      thesisJson(body, active ? "PUT" : "POST"),
      true,
    );
  }

  const draft = editing && editing !== "new" ? editing : defaults;
  return (
    <section className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">
          {zh ? "毕设模板" : "Thesis templates"}
        </h2>
        <Button
          type="button"
          disabled={busy || editing !== null}
          onClick={() => {
            setError(undefined);
            setEditing("new");
          }}
        >
          {zh ? "新增模板" : "New template"}
        </Button>
      </header>
      {editing && (
        <form
          key={editing === "new" ? "new" : editing.id}
          onSubmit={save}
          className="bg-card space-y-4 rounded-lg border p-4"
        >
          <h3 className="font-semibold">
            {editing === "new"
              ? zh
                ? "新增模板"
                : "New template"
              : zh
                ? "编辑模板"
                : "Edit template"}
          </h3>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="space-y-2 text-sm">
              <span>{zh ? "模板名称" : "Name"}</span>
              <Input
                name="name"
                required
                maxLength={100}
                defaultValue={draft.name}
              />
            </label>
            <label className="space-y-2 text-sm">
              <span>{zh ? "Gitee 仓库地址" : "Gitee repository URL"}</span>
              <Input
                type="url"
                name="repository"
                required
                placeholder="https://gitee.com/owner/repository"
                maxLength={300}
                defaultValue={draft.repository}
              />
            </label>
            <label className="space-y-2 text-sm">
              <span>{zh ? "默认分支" : "Default branch"}</span>
              <Input
                name="branch"
                required
                maxLength={120}
                defaultValue={draft.branch}
              />
            </label>
            <label className="space-y-2 text-sm">
              <span>{zh ? "PostgreSQL 版本" : "PostgreSQL version"}</span>
              <Input
                name="postgres_version"
                required
                maxLength={12}
                defaultValue={draft.postgres_version}
              />
            </label>
            <label className="space-y-2 text-sm">
              <span>
                {zh
                  ? "初始化脚本（每行一条，按执行顺序）"
                  : "Baseline scripts (one per line, in order)"}
              </span>
              <Textarea
                name="baseline_scripts"
                defaultValue={draft.baseline_scripts.join("\n")}
                placeholder="sql/schema.sql"
                required
              />
            </label>
            <label className="space-y-2 text-sm">
              <span>
                {zh
                  ? "项目配置入口（每行一条）"
                  : "Project configuration files (one per line)"}
              </span>
              <Textarea
                name="config_files"
                defaultValue={draft.config_files.join("\n")}
                placeholder="src/main/resources/application.yml"
                required
              />
            </label>
            <label className="space-y-2 text-sm">
              <span>
                {zh
                  ? "构建命令（JSON 参数数组）"
                  : "Build commands (JSON argument arrays)"}
              </span>
              <Textarea
                name="build_commands"
                defaultValue={JSON.stringify(draft.build_commands)}
                placeholder={'[["mvn","package"]]'}
                required
              />
            </label>
            <label className="space-y-2 text-sm">
              <span>
                {zh
                  ? "测试命令（JSON 参数数组）"
                  : "Test commands (JSON argument arrays)"}
              </span>
              <Textarea
                name="test_commands"
                defaultValue={JSON.stringify(draft.test_commands)}
                placeholder={'[["mvn","test"]]'}
                required
              />
            </label>
          </div>
          <div className="flex gap-2">
            <Button type="submit" disabled={busy}>
              {zh ? "保存" : "Save"}
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => {
                setEditing(null);
                setError(undefined);
              }}
            >
              {zh ? "取消" : "Cancel"}
            </Button>
          </div>
        </form>
      )}
      {(error != null || query.isError) && (
        <p role="alert" className="text-destructive text-sm">
          {error instanceof Error && error.message === "invalid_commands"
            ? zh
              ? '命令必须是非空的 JSON 参数数组，例如 [["mvn","test"]]。'
              : 'Enter nonempty JSON argument arrays such as [["mvn","test"]].'
            : thesisError(error ?? query.error, zh)}
        </p>
      )}
      {query.isPending && <p role="status">{zh ? "正在加载" : "Loading"}</p>}
      {query.data?.items.length === 0 && (
        <p className="text-muted-foreground text-sm">
          {zh ? "还没有模板。" : "No templates yet."}
        </p>
      )}
      {!!query.data?.items.length && (
        <div className="bg-card overflow-x-auto rounded-lg border">
          <table className="w-full text-left text-sm">
            <thead className="bg-muted/50">
              <tr>
                <th className="p-3">{zh ? "模板" : "Template"}</th>
                <th className="p-3">{zh ? "状态" : "Status"}</th>
                <th className="p-3">{zh ? "操作" : "Actions"}</th>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((item) => (
                <tr key={item.id} className="border-t">
                  <td className="p-3">
                    <p className="font-medium">{item.name}</p>
                    <p className="text-muted-foreground break-all">
                      {item.repository} · {item.branch}
                    </p>
                  </td>
                  <td className="p-3">
                    <p>
                      {item.enabled
                        ? zh
                          ? "已启用"
                          : "Enabled"
                        : item.validation
                          ? zh
                            ? "已校验"
                            : "Validated"
                          : zh
                            ? "待校验"
                            : "Unvalidated"}
                    </p>
                    {item.validation && (
                      <code title={item.validation.commit}>
                        {item.validation.commit.slice(0, 10)}
                      </code>
                    )}
                  </td>
                  <td className="p-3">
                    <div className="flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy || editing !== null}
                        onClick={() => {
                          setError(undefined);
                          setEditing(item);
                        }}
                      >
                        {zh ? "编辑" : "Edit"}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy || editing !== null}
                        onClick={() =>
                          void write("/" + item.id + "/validate", {
                            method: "POST",
                          })
                        }
                      >
                        {zh ? "校验" : "Validate"}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={
                          busy ||
                          editing !== null ||
                          (!item.validation && !item.enabled)
                        }
                        onClick={() =>
                          void write(
                            "/" + item.id,
                            thesisJson(
                              {
                                ...templateInput(item),
                                enabled: !item.enabled,
                              },
                              "PUT",
                            ),
                          )
                        }
                      >
                        {item.enabled
                          ? zh
                            ? "停用"
                            : "Disable"
                          : zh
                            ? "启用"
                            : "Enable"}
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
