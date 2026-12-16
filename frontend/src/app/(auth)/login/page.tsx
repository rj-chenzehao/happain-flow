"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/core/auth/AuthProvider";
import { resolveAuthNextPath } from "@/core/auth/next-path";
import { getBackendBaseURL } from "@/core/config";

export default function LoginPage() {
  const router = useRouter();
  const params = useSearchParams();
  const { isAuthenticated } = useAuth();
  const destination = resolveAuthNextPath(params.get("next"));
  const [account, setAccount] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (isAuthenticated) router.replace(destination);
  }, [destination, isAuthenticated, router]);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const response = await fetch(
        getBackendBaseURL() + "/api/v1/auth/login/local",
        {
          method: "POST",
          credentials: "include",
          body: new URLSearchParams({ username: account.trim(), password }),
        },
      );
      if (!response.ok) {
        setError(
          response.status === 429
            ? "尝试次数过多，请稍后再试。"
            : "账号或密码错误。",
        );
        return;
      }
      const { needs_setup } = (await response.json()) as {
        needs_setup: boolean;
      };
      window.location.assign(needs_setup ? "/setup" : destination);
    } catch {
      setError("无法连接后端，请检查 Gateway 是否运行。");
    } finally {
      setBusy(false);
    }
  }

  if (isAuthenticated) return <p>正在进入工作台…</p>;

  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <form className="grid w-full max-w-sm gap-4" onSubmit={signIn}>
        <h1 className="text-2xl font-semibold">管理员登录</h1>
        <label className="grid gap-2">
          账号
          <Input
            autoComplete="username"
            value={account}
            onChange={(event) => setAccount(event.target.value)}
            required
          />
        </label>
        <label className="grid gap-2">
          密码
          <Input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </label>
        {error && (
          <p role="alert" className="text-destructive text-sm">
            {error}
          </p>
        )}
        <Button type="submit" disabled={busy}>
          {busy ? "登录中" : "登录"}
        </Button>
      </form>
    </main>
  );
}
