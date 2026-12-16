"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";
import {
  changeMCPUserConnection,
  loadMCPUserConnections,
} from "@/core/mcp/user-oauth";

export function MCPUserConnections({
  userId,
  query,
  callbackStatus,
}: {
  userId: string;
  query: string;
  callbackStatus: "connected" | "failed" | null;
}) {
  const { t } = useI18n();
  const copy = t.capabilities.mcpConnections;
  const client = useQueryClient();
  const [authorizationFailed, setAuthorizationFailed] = useState(false);
  const callbackFailed = callbackStatus === "failed";
  // Configuration changes already invalidate the MCP query family.
  const queryKey = ["mcpConfig", "user-oauth", userId];
  const connections = useQuery({
    queryKey,
    queryFn: ({ signal }) => loadMCPUserConnections(signal),
    retry: false,
  });
  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") return;
    const channel = new BroadcastChannel(`mcp-user-oauth:${userId}`);
    channel.onmessage = (event: MessageEvent<unknown>) => {
      if (event.data !== "connected" && event.data !== "failed") return;
      setAuthorizationFailed(event.data === "failed");
      void client.invalidateQueries({
        queryKey: ["mcpConfig", "user-oauth", userId],
      });
    };
    if (callbackStatus) channel.postMessage(callbackStatus);
    return () => channel.close();
  }, [callbackStatus, client, userId]);
  const change = useMutation({
    mutationFn: async ({
      serverKey,
      action,
      authorizationWindow,
    }: {
      serverKey: string;
      action: "connect" | "disconnect";
      authorizationWindow?: Window;
    }) => {
      try {
        const url = await changeMCPUserConnection(serverKey, action);
        if (url && authorizationWindow && !authorizationWindow.closed) {
          authorizationWindow.location.replace(url);
        }
      } catch (error) {
        authorizationWindow?.close();
        throw error;
      }
    },
    retry: false,
    onSuccess: async (_, { action }) => {
      if (action === "disconnect") await client.invalidateQueries({ queryKey });
    },
  });
  const visible = (connections.data ?? []).filter((item) =>
    item.display_name.toLowerCase().includes(query.trim().toLowerCase()),
  );
  if (!visible.length && !connections.isError && !callbackFailed) return null;

  return (
    <section
      id="my-mcp-connections"
      aria-labelledby="my-mcp-connections-heading"
      className="space-y-3 rounded-lg border px-4 py-4"
    >
      <h3 id="my-mcp-connections-heading" className="text-base font-semibold">
        {copy.title}
      </h3>
      {(change.isError || callbackFailed || authorizationFailed) && (
        <p role="alert" className="text-destructive text-sm">
          {copy.actionFailed}
        </p>
      )}
      {connections.isError ? (
        <p role="alert" className="text-destructive text-sm">
          {copy.loadFailed}
        </p>
      ) : (
        <ul className="divide-y">
          {visible.map((item) => {
            const canDisconnect =
              item.status === "connected" || item.status === "removed";
            const actionLabel = canDisconnect
              ? copy.disconnect
              : item.status === "reconnect_required"
                ? copy.reconnect
                : t.capabilities.connect;
            return (
              <li
                key={item.server_key}
                className="flex items-center gap-3 py-2"
              >
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium [overflow-wrap:anywhere]">
                    {item.display_name}
                  </p>
                  <p className="text-muted-foreground text-sm">
                    {copy.status[item.status]}
                  </p>
                </div>
                {item.status !== "unavailable" && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={change.isPending}
                    aria-label={copy.action(actionLabel, item.display_name)}
                    onClick={() => {
                      setAuthorizationFailed(false);
                      change.reset();
                      if (canDisconnect) {
                        change.mutate({
                          serverKey: item.server_key,
                          action: "disconnect",
                        });
                        return;
                      }
                      const authorizationWindow = window.open(
                        "about:blank",
                        "_blank",
                        "popup",
                      );
                      if (!authorizationWindow) {
                        setAuthorizationFailed(true);
                        return;
                      }
                      authorizationWindow.opener = null;
                      change.mutate({
                        serverKey: item.server_key,
                        action: "connect",
                        authorizationWindow,
                      });
                    }}
                  >
                    {actionLabel}
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
