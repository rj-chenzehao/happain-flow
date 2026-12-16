import { afterEach, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

const replace = rs.fn();
const push = rs.fn();
// Next's app router object is stable across renders; a fresh object per call
// would re-run every effect that depends on it.
const router = { push, replace };
const redirect = rs.fn((url: string) => {
  throw new Error(`NEXT_REDIRECT ${url}`);
});
let searchParams = new URLSearchParams();

rs.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => window.location.pathname,
  useSearchParams: () => searchParams,
  redirect: (url: string) => redirect(url),
}));
rs.mock("@/env", () => ({
  env: { NEXT_PUBLIC_STATIC_WEBSITE_ONLY: "false" },
}));
rs.mock("@/core/auth/server", () => ({ getServerSideUser: rs.fn() }));
rs.mock("@/core/i18n/server", () => ({
  detectLocaleServer: async () => "en-US",
}));
rs.mock("@/core/i18n/context", () => ({
  I18nProvider: ({ children }: { children: ReactNode }) => children,
}));
rs.mock("@/core/i18n/hooks", () => ({ useI18n: () => ({ t: enUS }) }));
rs.mock("next-themes", () => ({
  useTheme: () => ({ theme: "light", resolvedTheme: "light" }),
}));
rs.mock("@/components/ui/flickering-grid", () => ({
  FlickeringGrid: () => null,
}));
import AuthLayout from "@/app/(auth)/layout";
import LoginPage from "@/app/(auth)/login/page";
import { getServerSideUser } from "@/core/auth/server";
import { enUS } from "@/core/i18n/locales/en-US";

const user = {
  id: "admin-1",
  email: "admin@example.com",
  system_role: "admin",
  needs_setup: false,
};

afterEach(() => {
  cleanup();
  rs.clearAllMocks();
  searchParams = new URLSearchParams();
});

it("renders only the administrator credential form when signed out", async () => {
  rs.mocked(getServerSideUser).mockResolvedValue({ tag: "unauthenticated" });
  render(await AuthLayout({ children: <LoginPage /> }));
  expect(screen.getByLabelText("账号")).toBeTruthy();
  expect(screen.getByLabelText("密码")).toBeTruthy();
  expect(screen.getAllByRole("button")).toHaveLength(1);
});

it("preserves a safe workspace return path for the existing administrator", async () => {
  const next = "/workspace/chats/example?tab=files";
  searchParams = new URLSearchParams({ next });
  rs.mocked(getServerSideUser).mockResolvedValue({
    tag: "authenticated",
    user,
  });
  render(await AuthLayout({ children: <LoginPage /> }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith(next));
});
