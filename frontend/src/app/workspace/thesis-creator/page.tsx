"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { ThesisCreatorForm } from "@/components/workspace/thesis-creator-form";
import { useThesisAccess } from "@/components/workspace/thesis-entry";
import { useI18n } from "@/core/i18n/hooks";
import {
  thesisError,
  thesisRequest,
  thesisStages,
  type ThesisProject,
} from "@/core/thesis-creator";

export default function ThesisProjectsPage() {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const { authorized, pending, userId } = useThesisAccess();
  const projects = useQuery({
    queryKey: ["thesis", "projects", userId],
    enabled: authorized,
    retry: false,
    queryFn: ({ signal }) =>
      thesisRequest<{ items: ThesisProject[] }>("/projects", userId, {
        signal,
      }),
  });

  return (
    <main className="h-full overflow-y-auto p-6 sm:p-8">
      <div className="mx-auto max-w-3xl space-y-8">
        <h1 className="text-2xl font-semibold">
          {zh ? "毕设项目开发" : "Thesis project development"}
        </h1>
        {pending && <p role="status">{zh ? "正在加载" : "Loading"}</p>}
        {!pending && !authorized && (
          <p role="alert">
            {thesisError(new Error("thesis_access_denied"), zh)}
          </p>
        )}
        {authorized && (
          <>
            <ThesisCreatorForm key={userId} />
            <section className="space-y-3">
              <h2 className="text-lg font-semibold">
                {zh ? "项目记录" : "Projects"}
              </h2>
              {projects.isPending && (
                <p role="status">{zh ? "正在加载" : "Loading"}</p>
              )}
              {projects.isError && (
                <p role="alert" className="text-destructive">
                  {thesisError(projects.error, zh)}
                </p>
              )}
              {projects.data?.items.length === 0 && (
                <p className="text-muted-foreground text-sm">
                  {zh ? "还没有项目。" : "No projects yet."}
                </p>
              )}
              {projects.data?.items.map((project) => (
                <Link
                  key={project.id}
                  href={"/workspace/thesis-creator/" + project.id}
                  className="bg-card hover:bg-muted flex flex-wrap items-center justify-between gap-2 rounded-lg border p-4"
                >
                  <span className="font-medium">{project.title}</span>
                  <span className="text-muted-foreground text-sm">
                    {project.template_name} ·{" "}
                    {thesisStages[project.stage][zh ? 0 : 1]}
                  </span>
                </Link>
              ))}
            </section>
          </>
        )}
      </div>
    </main>
  );
}
