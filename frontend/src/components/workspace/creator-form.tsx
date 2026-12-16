import { XIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";
import type { Translations } from "@/core/i18n/locales/types";

export function creatorAccessMessage(
  copy: Translations["creator"],
  pending: boolean,
  error: unknown,
  unavailable = copy.unavailable,
) {
  if (pending) return copy.checking;
  const code = error instanceof Error ? error.message : "";
  if (code === "assets_access_denied") return copy.ownerRequired;
  if (code === "thesis_access_denied") return copy.accessDenied;
  return unavailable;
}

export function CreatorFormPanel({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <section
      aria-label={title}
      className="bg-card space-y-3 rounded-2xl border p-4 shadow-xs sm:p-5"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold">{title}</h2>
        <Button
          type="button"
          size="icon-sm"
          variant="ghost"
          aria-label={t.common.close}
          onClick={onClose}
        >
          <XIcon />
        </Button>
      </div>
      {children}
    </section>
  );
}
