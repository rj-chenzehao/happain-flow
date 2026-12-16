"use client";

import dynamic from "next/dynamic";
import type { ComponentType } from "react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fetch } from "@/core/api/fetcher";
import { capabilityCopy } from "@/core/capabilities/copy";
import {
  capabilityRequest,
  useCapabilityInstallations,
  useInstallCapability,
} from "@/core/capabilities/hooks";
import type { PluginManifest } from "@/core/capabilities/types";
import { getBackendBaseURL } from "@/core/config";
import { useI18n } from "@/core/i18n/hooks";

/**
 * Returns null for input the URL parser rejects. Its TypeError message is the
 * browser's own wording, in English, so callers show their localized copy.
 */
function parseUrl(value: string): URL | null {
  try {
    return new URL(value);
  } catch {
    return null;
  }
}

export type PluginSettingsProps = {
  plugin: PluginManifest;
  onSaved: () => void;
  canManage: boolean;
};
function ConfiguredPluginSettings({
  plugin,
  onSaved,
  canManage,
}: PluginSettingsProps) {
  const { locale } = useI18n();
  const copy = capabilityCopy(locale);
  const install = useInstallCapability();
  const [fields, setFields] = useState<Record<string, string>>({
    name: plugin.id,
  });
  const [error, setError] = useState<string | null>(null);
  async function save(event: React.FormEvent) {
    event.preventDefault();
    try {
      let configuration: Record<string, unknown>;
      if (plugin.adapter === "business") {
        configuration = Object.fromEntries(
          Object.entries(fields).filter(([key]) => key !== "name"),
        );
      } else {
        const url = parseUrl(fields.url ?? "");
        if (
          !url ||
          !["https:", "http:"].includes(url.protocol) ||
          url.username ||
          url.password
        )
          throw new Error(copy.invalidUrl);
        configuration = {
          enabled: true,
          type: "http",
          url: url.toString(),
          description:
            plugin.description[locale] ?? plugin.description["en-US"],
          ...(fields.authorization
            ? { headers: { Authorization: fields.authorization } }
            : {}),
        };
      }
      await install.mutateAsync({
        plugin_id: plugin.id,
        name: fields.name?.trim() ?? "",
        configuration,
      });
      toast.success(copy.saved);
      onSaved();
    } catch (error) {
      setError(error instanceof Error ? error.message : String(error));
    }
  }
  return (
    <form className="space-y-4" onSubmit={(event) => void save(event)}>
      <p className="text-muted-foreground text-sm leading-6">
        {plugin.setup[locale] ?? plugin.setup["en-US"]}
      </p>
      {Object.entries(plugin.config_schema.properties ?? {}).map(
        ([key, schema]) => (
          <div key={key} className="space-y-1.5">
            <label
              htmlFor={`plugin-field-${key}`}
              className="text-sm font-medium"
            >
              {copy[key as keyof typeof copy] ?? schema.title ?? key}
            </label>
            <Input
              id={`plugin-field-${key}`}
              type={schema.format === "password" ? "password" : "text"}
              autoComplete="off"
              required={plugin.config_schema.required?.includes(key)}
              value={fields[key] ?? ""}
              disabled={!canManage || install.isPending}
              onChange={(event) =>
                setFields((previous) => ({
                  ...previous,
                  [key]: event.target.value,
                }))
              }
            />
          </div>
        ),
      )}
      <p className="text-muted-foreground text-xs leading-5">
        {copy.accountHint}
      </p>
      {error && (
        <p role="alert" className="text-destructive text-sm">
          {error}
        </p>
      )}
      <Button type="submit" disabled={!canManage || install.isPending}>
        {copy.save}
      </Button>
    </form>
  );
}
const LarkSettings = dynamic(() =>
  import("./lark-plugin-settings").then((module) => module.LarkPluginSettings),
);

function OpenMotionSettings({ plugin, canManage }: PluginSettingsProps) {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  const connections = useCapabilityInstallations("openmotion");
  const installation = connections.data?.items.find(
    (item) => item.scope === "deployment",
  );
  const install = useInstallCapability();
  const [working, setWorking] = useState(false);
  const [verifiedInstallation, setVerifiedInstallation] = useState<string>();
  const [error, setError] = useState("");
  async function perform(action: "install" | "toggle" | "test") {
    setWorking(true);
    setVerifiedInstallation(undefined);
    setError("");
    try {
      if (action === "install") {
        await install.mutateAsync({
          plugin_id: plugin.id,
          name: plugin.id,
          configuration: {},
          scope: "deployment",
        });
      } else if (installation && action === "test") {
        await capabilityRequest(
          `openmotion/${encodeURIComponent(installation.id)}/test`,
          { method: "POST" },
        );
        setVerifiedInstallation(installation.id);
      } else if (installation) {
        const response = await fetch(getBackendBaseURL() + "/api/mcp/config", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            server_name: installation.reference,
            enabled: !installation.enabled,
          }),
        });
        if (!response.ok)
          throw new Error(
            zh ? "更新连接状态失败" : "Could not update connection",
          );
        await connections.refetch();
      }
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "";
      const messages: Record<string, [string, string]> = {
        openmotion_launcher_missing: [
          "Gateway 找不到 OpenMotion 启动器。",
          "Gateway could not find the OpenMotion launcher.",
        ],
        openmotion_required_tools_missing: [
          "OpenMotion 缺少分镜所需的工具。",
          "OpenMotion is missing the storyboard tools.",
        ],
        openmotion_workspace_unavailable: [
          "Gateway 无法访问 OpenMotion 工作区。",
          "Gateway could not access the OpenMotion workspace.",
        ],
        openmotion_connection_changed: [
          "Gateway 的启动器与已安装连接的配置不一致。",
          "The Gateway launcher differs from the installed connection.",
        ],
      };
      setError(messages[message]?.[zh ? 0 : 1] ?? message);
    } finally {
      setWorking(false);
    }
  }
  return (
    <div className="space-y-4">
      <p className="text-muted-foreground text-sm">
        {plugin.setup[locale] ?? plugin.setup["en-US"]}
      </p>
      <p role="status" className="text-sm">
        {connections.isLoading
          ? zh
            ? "读取安装状态…"
            : "Checking installation…"
          : installation
            ? installation.enabled
              ? zh
                ? "已安装 · 已启用"
                : "Installed · Enabled"
              : zh
                ? "已安装 · 已停用"
                : "Installed · Disabled"
            : zh
              ? "未安装"
              : "Not installed"}
        {installation?.enabled &&
          (verifiedInstallation === installation.id
            ? zh
              ? " · Gateway 连接测试通过"
              : " · Gateway connection verified"
            : zh
              ? " · 未测试连接"
              : " · Connection unverified")}
      </p>
      {error && (
        <p role="alert" className="text-destructive text-sm">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          disabled={!canManage || working || connections.isLoading}
          onClick={() => void perform(installation ? "toggle" : "install")}
        >
          {installation
            ? installation.enabled
              ? zh
                ? "停用"
                : "Disable"
              : zh
                ? "启用"
                : "Enable"
            : zh
              ? "安装连接"
              : "Install connection"}
        </Button>
        {installation && (
          <Button
            variant="outline"
            disabled={!canManage || working || !installation.enabled}
            onClick={() => void perform("test")}
          >
            {zh ? "测试连接" : "Test connection"}
          </Button>
        )}
      </div>
    </div>
  );
}
/** One registration per integration flow, never one conditional per catalog item. */
export const pluginSettingsAdapters: Record<
  string,
  ComponentType<PluginSettingsProps>
> = {
  mcp: ConfiguredPluginSettings,
  openmotion: OpenMotionSettings,
  business: ConfiguredPluginSettings,
  lark: () => <LarkSettings />,
};
