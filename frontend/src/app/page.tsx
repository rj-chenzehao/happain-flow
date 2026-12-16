import { redirect } from "next/navigation";

import { DEFAULT_AUTH_NEXT_PATH } from "@/core/auth/next-path";
import { getServerSideUser } from "@/core/auth/server";
import { ACCOUNT_DISABLED_LOGIN_URL, assertNever } from "@/core/auth/types";
import { isStaticWebsiteOnly } from "@/core/static-mode";

export default async function HomePage() {
  if (isStaticWebsiteOnly()) {
    const { LandingPageClient } =
      await import("@/components/landing/landing-page-client");
    return <LandingPageClient />;
  }

  const result = await getServerSideUser();
  switch (result.tag) {
    case "authenticated":
    case "gateway_unavailable":
      redirect(DEFAULT_AUTH_NEXT_PATH);
    case "needs_setup":
    case "system_setup_required":
      redirect("/setup");
    case "unauthenticated":
      redirect("/login");
    case "account_disabled":
      redirect(ACCOUNT_DISABLED_LOGIN_URL);
    case "config_error":
      throw new Error(result.message);
    default:
      assertNever(result);
  }
}
