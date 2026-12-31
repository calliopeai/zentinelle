"use client";

import { useMutation } from "@apollo/client/react";
import * as React from "react";

import { useCapabilities } from "@/components/PermissionGuard";
import { useEndpoints } from "@/graphql/agents/hooks";
import { UPDATE_AGENT_ENDPOINT } from "@/graphql/agents/mutations";
import {
  endpointToMcpServer,
  type McpServerRecord,
  type McpToolDescriptor,
} from "@/lib/mcp-registry";
import { hasCapability } from "@/ui/product";
import { McpRegistryScreen } from "@/ui/screens/integrations/McpRegistryScreen";

export default function McpRegistryPage() {
  const capabilities = useCapabilities();
  const canMutate = hasCapability(capabilities, "mutate");
  const { endpoints, loading, error, refetch } = useEndpoints({
    agentType: "mcp",
  });
  const [updateEndpoint] = useMutation(UPDATE_AGENT_ENDPOINT);

  const servers = React.useMemo(
    () => endpoints.map(endpointToMcpServer),
    [endpoints],
  );

  const handlePinManifest = React.useCallback(
    async (
      server: McpServerRecord,
      digest: string,
      tools: readonly McpToolDescriptor[],
    ) => {
      const nextMetadata = {
        ...server.rawMetadata,
        pinned_manifest_digest: digest,
        observed_manifest_digest: digest,
        last_pinned_at: new Date().toISOString(),
        tools,
      };
      const result = await updateEndpoint({
        variables: {
          input: {
            id: server.id,
            metadata: nextMetadata,
          },
        },
      });
      const payload = (
        result.data as {
          updateAgentEndpoint?: { success?: boolean; error?: string };
        }
      )?.updateAgentEndpoint;
      if (payload && payload.success === false) {
        throw new Error(payload.error || "Failed to pin manifest digest.");
      }
      await refetch();
    },
    [updateEndpoint, refetch],
  );

  const handleToggleStrictPin = React.useCallback(
    async (server: McpServerRecord, strict: boolean) => {
      const nextMetadata = {
        ...server.rawMetadata,
        strict_digest_pin: strict,
      };
      const result = await updateEndpoint({
        variables: {
          input: {
            id: server.id,
            metadata: nextMetadata,
          },
        },
      });
      const payload = (
        result.data as {
          updateAgentEndpoint?: { success?: boolean; error?: string };
        }
      )?.updateAgentEndpoint;
      if (payload && payload.success === false) {
        throw new Error(payload.error || "Failed to update strict pin mode.");
      }
      await refetch();
    },
    [updateEndpoint, refetch],
  );

  return (
    <McpRegistryScreen
      servers={servers}
      loading={loading}
      error={error ? { message: error.message } : null}
      canMutate={canMutate}
      onRefresh={() => {
        void refetch();
      }}
      onPinManifest={handlePinManifest}
      onToggleStrictPin={handleToggleStrictPin}
    />
  );
}
