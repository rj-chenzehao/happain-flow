"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { useI18n } from "@/core/i18n/hooks";
import {
  videoError,
  videoRequest,
  type VideoProject,
} from "@/core/video-creator";

export default function VideoProjectsPage() {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const query = useQuery({
    queryKey: ["video-creator", "projects"],
    queryFn: () => videoRequest<VideoProject[]>("/projects"),
  });
  return (
    <main className="h-full overflow-y-auto p-6 sm:p-8">
      <div className="mx-auto max-w-3xl space-y-4">
        <h1 className="text-2xl font-semibold">
          {zh ? "视频会话" : "Video projects"}
        </h1>
        {query.isError && <p role="alert">{videoError(query.error, zh)}</p>}
        {query.data?.map((project) => (
          <Link
            className="bg-card hover:bg-muted block rounded-xl border p-4"
            key={project.id}
            href={"/workspace/video-creator/" + project.id}
          >
            {project.theme}
            <span className="text-muted-foreground ml-3 text-xs">
              {project.ratio} · {project.seconds}s
            </span>
          </Link>
        ))}
      </div>
    </main>
  );
}
