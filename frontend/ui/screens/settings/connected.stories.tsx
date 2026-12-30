import type { Meta, StoryObj } from "@storybook/react-vite";
import { within } from "storybook/test";

import {
  apiKeyMocks,
  astroliftInstalls,
  enrollmentCode,
  legalHoldMocks,
  organizationMocks,
  retentionMocks,
  runtime,
} from "../../storybook/fixtures/settings";
import { capabilitiesOf } from "../../storybook/session";
import { ShellStory } from "../../storybook/ShellStory";
import {
  ApiKeysConnected,
  GeneralConnected,
  IdentitySettingsConnected,
  IntegrationsConnected,
  RetentionConnected,
  SettingsAssistantConnected,
  type SettingsRestClient,
} from "./connected";

const done = async () => ({});

/** The area's REST calls, answered from fixtures. */
const rest: SettingsRestClient = {
  runtime: async () => runtime,
  stage: done,
  transition: done,
  rollback: done,
  installs: async () => astroliftInstalls,
  enrollmentCode: async () => enrollmentCode,
  disconnect: done,
  revokeCluster: done,
  identityTenants: async () => ({
    active_tenant_id: "acme-prod",
    tenants: [
      { tenant_id: "acme-prod", role: "zentinelle_admin", is_default: true },
    ],
  }),
  mfaEnroll: async (name) => ({
    device_id: "dev-1",
    name,
    secret: "JBSWY3DPEHPK3PXP",
    provisioning_uri:
      "otpauth://totp/Zentinelle:admin?secret=JBSWY3DPEHPK3PXP&issuer=Zentinelle",
    recovery_codes: ["ABCD-1234", "EFGH-5678"],
    active: false,
  }),
  mfaVerify: async () => ({ verified: true, active: true, method: "totp" }),
  mfaDisable: async () => ({ disabled: true }),
  mintEnrollmentToken: async (input) => ({
    id: "enr-1",
    tenant_id: "acme-prod",
    token: "znt_enr_story_token",
    token_prefix: "znt_enr_story",
    max_uses: input.max_uses,
    allowed_agent_types: input.allowed_agent_types,
    expires_at: "2026-12-30T23:55:00Z",
  }),
};

/**
 * The containers on the app's own hooks and documents, answered by the
 * foundation's MockLink and the fixtures above: what each route renders.
 */
const meta = {
  title: "Settings/Connected",
  parameters: { layout: "fullscreen" },
} satisfies Meta;
export default meta;
type S = StoryObj;

const admin = capabilitiesOf("admin");

export const General: S = {
  parameters: { graphql: { mocks: organizationMocks.full } },
  render: () => (
    <ShellStory path="/settings" role="admin" defaultAssistantHidden>
      <GeneralConnected capabilities={admin} tab="organization" client={rest} />
    </ShellStory>
  ),
};

export const Runtime: S = {
  parameters: { graphql: { mocks: organizationMocks.full } },
  render: () => (
    <ShellStory
      path="/settings?tab=runtime"
      role="admin"
      defaultAssistantHidden
    >
      <GeneralConnected capabilities={admin} tab="runtime" client={rest} />
    </ShellStory>
  ),
};

/** Settings is admin-only: an operator gets the 403 page. */
export const Forbidden: S = {
  render: () => (
    <ShellStory path="/settings" role="operator" defaultAssistantHidden>
      <GeneralConnected
        capabilities={capabilitiesOf("operator")}
        tab="organization"
        client={rest}
      />
    </ShellStory>
  ),
  play: async ({ canvasElement }) => {
    await within(canvasElement).findByRole("heading", { name: "General" });
  },
};

export const Assistant: S = {
  render: () => (
    <ShellStory path="/settings/assistant" role="admin" defaultAssistantHidden>
      <SettingsAssistantConnected capabilities={admin} client={rest} />
    </ShellStory>
  ),
};

export const Identity: S = {
  render: () => (
    <ShellStory path="/settings/identity" role="admin" defaultAssistantHidden>
      <IdentitySettingsConnected
        capabilities={admin}
        client={rest}
        baseUrl="https://zentinelle.example.com"
      />
    </ShellStory>
  ),
};

export const ApiKeys: S = {
  parameters: { graphql: { mocks: apiKeyMocks.full } },
  render: () => (
    <ShellStory path="/settings/api-keys" role="admin" defaultAssistantHidden>
      <ApiKeysConnected capabilities={admin} />
    </ShellStory>
  ),
};

export const Integrations: S = {
  render: () => (
    <ShellStory path="/settings/astrolift" role="admin" defaultAssistantHidden>
      <IntegrationsConnected
        capabilities={admin}
        client={rest}
        zentinelleUrl="https://zentinelle.example.com"
      />
    </ShellStory>
  ),
};

export const Retention: S = {
  parameters: {
    graphql: { mocks: [...retentionMocks.full, ...legalHoldMocks.full] },
  },
  render: () => (
    <ShellStory path="/settings/retention" role="admin" defaultAssistantHidden>
      <RetentionConnected capabilities={admin} tab="policies" />
    </ShellStory>
  ),
};

export const LegalHolds: S = {
  parameters: {
    graphql: { mocks: [...retentionMocks.full, ...legalHoldMocks.full] },
  },
  render: () => (
    <ShellStory
      path="/settings/retention/legal-holds"
      role="admin"
      defaultAssistantHidden
    >
      <RetentionConnected capabilities={admin} tab="legal-holds" />
    </ShellStory>
  ),
};
