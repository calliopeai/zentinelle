"use client";

import {
  Button,
  Field,
  Input,
  PageFrame,
  Panel,
  Section,
  StatusBadge,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@calliopelabs/ui";
import {
  CpuIcon,
  KeyRoundIcon,
  ShieldCheckIcon,
  ShieldOffIcon,
} from "lucide-react";
import * as React from "react";

import { CopyField } from "../../shared/CopyField";
import {
  formatDate,
  settingsCrumbs,
  splitList,
  type EnrollmentTokenRequest,
  type EnrollmentTokenResponse,
  type MFADisableRequest,
  type MFADisableResponse,
  type MFAEnrollResponse,
  type MFAVerifyRequest,
  type MFAVerifyResponse,
} from "./model";

export type IdentityTab = "mfa" | "sso" | "workload";

export interface IdentitySettingsScreenProps {
  /** Active tenant ID for SAML metadata/ACS URLs and attestation examples. */
  tenantId: string;
  /** Console/API origin, e.g. https://console.acme.example. */
  baseUrl: string;
  defaultTab?: IdentityTab;
  onMfaEnroll: (name: string) => Promise<MFAEnrollResponse>;
  onMfaVerify: (input: MFAVerifyRequest) => Promise<MFAVerifyResponse>;
  onMfaDisable: (input: MFADisableRequest) => Promise<MFADisableResponse>;
  onMintEnrollmentToken: (
    input: EnrollmentTokenRequest,
  ) => Promise<EnrollmentTokenResponse>;
}

const buildAttestationExamples = (baseUrl: string, tenantId: string) => {
  const origin =
    baseUrl.replace(/\/+$/, "") || "https://zentinelle.example.com";
  const tid = tenantId || "<tenant_id>";
  const endpoint = `${origin}/api/zentinelle/v1/identity/attest`;
  return {
    endpoint,
    k8s: JSON.stringify(
      {
        tenant_id: tid,
        attestation: {
          method: "k8s_sa",
          token: "<projected-service-account-jwt>",
        },
      },
      null,
      2,
    ),
    spiffe: JSON.stringify(
      {
        tenant_id: tid,
        attestation: {
          method: "spiffe_jwt",
          token: "<spiffe-jwt-svid>",
        },
      },
      null,
      2,
    ),
    aws: JSON.stringify(
      {
        tenant_id: tid,
        attestation: {
          method: "aws_sts",
          http_method: "POST",
          url: "https://sts.amazonaws.com/?Action=GetCallerIdentity&Version=2011-06-15",
          headers: {
            Authorization: "AWS4-HMAC-SHA256 Credential=..., Signature=...",
            "X-Amz-Date": "20261230T000000Z",
          },
        },
      },
      null,
      2,
    ),
  };
};

/**
 * Settings > Identity & Access (`/settings/identity`):
 * - TOTP MFA enrollment, verification, and disablement
 * - SAML 2.0 & SCIM 2.0 endpoints with one-click copy and IdP guidance
 * - Workload attestation examples and short-lived single-use enrollment tokens
 */
export function IdentitySettingsScreen({
  tenantId,
  baseUrl,
  defaultTab = "mfa",
  onMfaEnroll,
  onMfaVerify,
  onMfaDisable,
  onMintEnrollmentToken,
}: IdentitySettingsScreenProps) {
  const [tab, setTab] = React.useState<IdentityTab>(defaultTab);

  // MFA state
  const [deviceName, setDeviceName] = React.useState("Authenticator App");
  const [enrolled, setEnrolled] = React.useState<MFAEnrollResponse | null>(
    null,
  );
  const [verifyCode, setVerifyCode] = React.useState("");
  const [verifyRecoveryCode, setVerifyRecoveryCode] = React.useState("");
  const [disableCode, setDisableCode] = React.useState("");
  const [disableRecoveryCode, setDisableRecoveryCode] = React.useState("");
  const [mfaStatus, setMfaStatus] = React.useState<
    "idle" | "pending" | "active" | "disabled"
  >("idle");
  const [mfaBusy, setMfaBusy] = React.useState(false);
  const [mfaNotice, setMfaNotice] = React.useState<string | null>(null);
  const [mfaError, setMfaError] = React.useState<string | null>(null);

  // SAML/SCIM tenant preview
  const [customTenant, setCustomTenant] = React.useState<string | null>(null);
  const displayedTenant = customTenant ?? tenantId;
  const resolvedTenant = displayedTenant.trim() || "<tenant_id>";
  const origin =
    baseUrl.replace(/\/+$/, "") || "https://zentinelle.example.com";
  const samlMetadataUrl = `${origin}/api/zentinelle/v1/identity/saml/${encodeURIComponent(resolvedTenant)}/metadata`;
  const samlAcsUrl = `${origin}/api/zentinelle/v1/identity/saml/${encodeURIComponent(resolvedTenant)}/acs`;
  const samlLoginUrl = `${origin}/api/zentinelle/v1/identity/saml/${encodeURIComponent(resolvedTenant)}/login`;
  const scimUsersUrl = `${origin}/api/zentinelle/v1/scim/v2/Users`;
  const scimGroupsUrl = `${origin}/api/zentinelle/v1/scim/v2/Groups`;

  // Enrollment token state
  const [tokenLabel, setTokenLabel] = React.useState("");
  const [ttlMinutes, setTtlMinutes] = React.useState("15");
  const [maxUses, setMaxUses] = React.useState("1");
  const [agentTypes, setAgentTypes] = React.useState("");
  const [minting, setMinting] = React.useState(false);
  const [mintError, setMintError] = React.useState<string | null>(null);
  const [mintedToken, setMintedToken] =
    React.useState<EnrollmentTokenResponse | null>(null);

  const examples = React.useMemo(
    () => buildAttestationExamples(origin, resolvedTenant),
    [origin, resolvedTenant],
  );

  const handleMfaEnroll = async (e: React.FormEvent) => {
    e.preventDefault();
    setMfaBusy(true);
    setMfaError(null);
    setMfaNotice(null);
    try {
      const result = await onMfaEnroll(
        deviceName.trim() || "Authenticator App",
      );
      setEnrolled(result);
      setMfaStatus("pending");
      setMfaNotice(
        "Scan or copy the TOTP provisioning URI into your authenticator app, save your recovery codes, then verify a 6-digit code below.",
      );
    } catch (err) {
      setMfaError(
        err instanceof Error ? err.message : "Failed to enroll MFA device.",
      );
    } finally {
      setMfaBusy(false);
    }
  };

  const handleMfaVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!verifyCode.trim() && !verifyRecoveryCode.trim()) {
      setMfaError("Enter a 6-digit TOTP code or a recovery code to verify.");
      return;
    }
    setMfaBusy(true);
    setMfaError(null);
    setMfaNotice(null);
    try {
      const result = await onMfaVerify({
        ...(enrolled?.device_id ? { device_id: enrolled.device_id } : {}),
        ...(verifyCode.trim() ? { code: verifyCode.trim() } : {}),
        ...(verifyRecoveryCode.trim()
          ? { recovery_code: verifyRecoveryCode.trim() }
          : {}),
      });
      if (result.verified) {
        setMfaStatus("active");
        setVerifyCode("");
        setVerifyRecoveryCode("");
        setMfaNotice(
          result.method === "recovery_code"
            ? `Verified via recovery code (${result.remaining_recovery_codes ?? 0} remaining).`
            : "TOTP MFA is verified and active on your account.",
        );
      }
    } catch (err) {
      setMfaError(
        err instanceof Error ? err.message : "MFA verification failed.",
      );
    } finally {
      setMfaBusy(false);
    }
  };

  const handleMfaDisable = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!disableCode.trim() && !disableRecoveryCode.trim()) {
      setMfaError("Enter a current TOTP code or recovery code to disable MFA.");
      return;
    }
    setMfaBusy(true);
    setMfaError(null);
    setMfaNotice(null);
    try {
      const result = await onMfaDisable({
        ...(disableCode.trim() ? { code: disableCode.trim() } : {}),
        ...(disableRecoveryCode.trim()
          ? { recovery_code: disableRecoveryCode.trim() }
          : {}),
      });
      if (result.disabled) {
        setMfaStatus("disabled");
        setEnrolled(null);
        setDisableCode("");
        setDisableRecoveryCode("");
        setMfaNotice("TOTP MFA has been disabled for your account.");
      }
    } catch (err) {
      setMfaError(
        err instanceof Error ? err.message : "Failed to disable MFA.",
      );
    } finally {
      setMfaBusy(false);
    }
  };

  const handleMintToken = async (e: React.FormEvent) => {
    e.preventDefault();
    const ttl = Number(ttlMinutes);
    const uses = Number(maxUses);
    if (!Number.isInteger(ttl) || ttl < 1 || ttl > 1440) {
      setMintError("TTL must be a whole number between 1 and 1440 minutes.");
      return;
    }
    if (!Number.isInteger(uses) || uses < 1) {
      setMintError("Max uses must be a whole number of at least 1.");
      return;
    }
    setMinting(true);
    setMintError(null);
    try {
      const created = await onMintEnrollmentToken({
        label: tokenLabel.trim(),
        ttl_minutes: ttl,
        max_uses: uses,
        allowed_agent_types: splitList(agentTypes),
      });
      setMintedToken(created);
      setTokenLabel("");
    } catch (err) {
      setMintError(
        err instanceof Error ? err.message : "Failed to mint enrollment token.",
      );
    } finally {
      setMinting(false);
    }
  };

  return (
    <PageFrame
      crumbs={settingsCrumbs("identity")}
      title="Identity & Access"
      description="Configure TOTP multi-factor authentication, SAML 2.0 SSO & SCIM 2.0 provisioning, and cryptographic workload attestation."
    >
      <Tabs
        value={tab}
        onValueChange={(next) => setTab(next as IdentityTab)}
        className="grid gap-6"
      >
        <TabsList>
          <TabsTrigger value="mfa">
            <ShieldCheckIcon aria-hidden className="size-4" />
            MFA (TOTP)
          </TabsTrigger>
          <TabsTrigger value="sso">
            <KeyRoundIcon aria-hidden className="size-4" />
            SAML 2.0 &amp; SCIM 2.0
          </TabsTrigger>
          <TabsTrigger value="workload">
            <CpuIcon aria-hidden className="size-4" />
            Workload Attestation &amp; Enrollment
          </TabsTrigger>
        </TabsList>

        <TabsContent value="mfa" className="grid gap-6">
          {mfaNotice && (
            <div
              role="status"
              className="rounded-lg border border-border bg-muted/40 p-3 text-sm"
            >
              {mfaNotice}
            </div>
          )}
          {mfaError && (
            <div
              role="alert"
              className="rounded-lg border border-danger-border bg-danger/5 p-3 text-sm text-danger"
            >
              {mfaError}
            </div>
          )}

          <Section
            title="Enroll authenticator device"
            description="Generate a TOTP secret and single-use recovery codes for your portal account."
          >
            <Panel className="grid gap-4 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-medium">MFA status</span>
                <StatusBadge
                  tone={
                    mfaStatus === "active"
                      ? "ok"
                      : mfaStatus === "pending"
                        ? "warn"
                        : "muted"
                  }
                >
                  {mfaStatus === "active"
                    ? "Active"
                    : mfaStatus === "pending"
                      ? "Pending verification"
                      : mfaStatus === "disabled"
                        ? "Disabled"
                        : "Not enrolled in this session"}
                </StatusBadge>
              </div>
              <form
                onSubmit={(e) => void handleMfaEnroll(e)}
                className="flex flex-wrap items-end gap-3"
              >
                <div className="min-w-60 flex-1">
                  <Field label="Device name">
                    <Input
                      value={deviceName}
                      onChange={(e) => setDeviceName(e.target.value)}
                      placeholder="Authenticator App"
                    />
                  </Field>
                </div>
                <Button type="submit" disabled={mfaBusy}>
                  {mfaBusy ? "Working…" : "Enroll TOTP device"}
                </Button>
              </form>

              {enrolled && (
                <div className="grid gap-4 rounded-lg border border-warning-border bg-warning/5 p-4">
                  <div>
                    <p className="text-sm font-medium">
                      Provisioning URI ({enrolled.name})
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Import this otpauth URI into 1Password, Okta Verify,
                      Google Authenticator, or Authy.
                    </p>
                  </div>
                  <CopyField
                    label="Copy otpauth URI"
                    value={enrolled.provisioning_uri}
                  />
                  <div>
                    <p className="mb-1 text-xs font-medium text-muted-foreground">
                      Manual secret key
                    </p>
                    <CopyField
                      label="Copy TOTP secret"
                      value={enrolled.secret}
                    />
                  </div>
                  <div className="grid gap-2">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-medium">
                        Recovery codes (shown once)
                      </p>
                      <CopyField
                        label="Copy all recovery codes"
                        value={enrolled.recovery_codes.join("\n")}
                        className="max-w-xs"
                      />
                    </div>
                    <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                      {enrolled.recovery_codes.map((code) => (
                        <li
                          key={code}
                          className="rounded border border-border bg-background px-2.5 py-1.5 text-center font-mono text-xs"
                        >
                          {code}
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}
            </Panel>
          </Section>

          <Section
            title="Verify TOTP or recovery code"
            description="Activate a pending authenticator device or confirm MFA for the current session."
          >
            <Panel className="p-4">
              <form
                onSubmit={(e) => void handleMfaVerify(e)}
                className="grid gap-4 sm:grid-cols-2"
              >
                <Field label="6-digit TOTP code">
                  <Input
                    value={verifyCode}
                    onChange={(e) => setVerifyCode(e.target.value)}
                    placeholder="123456"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                  />
                </Field>
                <Field label="Or recovery code">
                  <Input
                    value={verifyRecoveryCode}
                    onChange={(e) => setVerifyRecoveryCode(e.target.value)}
                    placeholder="ABCD-1234"
                  />
                </Field>
                <div className="sm:col-span-2">
                  <Button type="submit" disabled={mfaBusy}>
                    Verify &amp; activate
                  </Button>
                </div>
              </form>
            </Panel>
          </Section>

          <Section
            title="Disable MFA"
            description="Requires a valid TOTP code or unused recovery code from your active device."
          >
            <Panel className="p-4">
              <form
                onSubmit={(e) => void handleMfaDisable(e)}
                className="grid gap-4 sm:grid-cols-2"
              >
                <Field label="Current TOTP code">
                  <Input
                    value={disableCode}
                    onChange={(e) => setDisableCode(e.target.value)}
                    placeholder="123456"
                    inputMode="numeric"
                  />
                </Field>
                <Field label="Or recovery code">
                  <Input
                    value={disableRecoveryCode}
                    onChange={(e) => setDisableRecoveryCode(e.target.value)}
                    placeholder="ABCD-1234"
                  />
                </Field>
                <div className="sm:col-span-2">
                  <Button
                    type="submit"
                    variant="destructive"
                    disabled={mfaBusy}
                  >
                    <ShieldOffIcon aria-hidden className="size-4" />
                    Disable MFA
                  </Button>
                </div>
              </form>
            </Panel>
          </Section>
        </TabsContent>

        <TabsContent value="sso" className="grid gap-6">
          <Section
            title="SAML 2.0 Service Provider endpoints"
            description="Paste these tenant-scoped URLs into Okta, Microsoft Entra ID, or Google Workspace."
          >
            <Panel className="grid gap-4 p-4">
              <div className="max-w-sm">
                <Field
                  label="Tenant ID"
                  hint="Endpoints below automatically reflect this tenant identifier."
                >
                  <Input
                    value={displayedTenant}
                    onChange={(e) => setCustomTenant(e.target.value)}
                    placeholder="acme-prod"
                  />
                </Field>
              </div>
              <div className="grid gap-2">
                <p className="text-xs font-medium text-muted-foreground">
                  SP Metadata URL (Entity ID / Audience URI)
                </p>
                <CopyField
                  label="Copy SAML SP Metadata URL"
                  value={samlMetadataUrl}
                />
              </div>
              <div className="grid gap-2">
                <p className="text-xs font-medium text-muted-foreground">
                  Assertion Consumer Service (ACS / Single Sign-On URL)
                </p>
                <CopyField label="Copy SAML ACS URL" value={samlAcsUrl} />
              </div>
              <div className="grid gap-2">
                <p className="text-xs font-medium text-muted-foreground">
                  SP-Initiated Login URL
                </p>
                <CopyField label="Copy SAML Login URL" value={samlLoginUrl} />
              </div>
            </Panel>
          </Section>

          <Section
            title="SCIM 2.0 directory provisioning"
            description="Automate user lifecycle, group sync, and deprovisioning with RFC 7644 endpoints."
          >
            <Panel className="grid gap-4 p-4">
              <div className="grid gap-2">
                <p className="text-xs font-medium text-muted-foreground">
                  SCIM 2.0 Users Endpoint
                </p>
                <CopyField
                  label="Copy SCIM Users endpoint"
                  value={scimUsersUrl}
                />
              </div>
              <div className="grid gap-2">
                <p className="text-xs font-medium text-muted-foreground">
                  SCIM 2.0 Groups Endpoint
                </p>
                <CopyField
                  label="Copy SCIM Groups endpoint"
                  value={scimGroupsUrl}
                />
              </div>
              <div className="rounded-lg border border-border bg-muted/30 p-3 text-xs text-muted-foreground">
                <p className="mb-1 font-medium text-foreground">
                  Setup guidance
                </p>
                <ul className="list-disc space-y-1 pl-4">
                  <li>
                    Set SAML NameID format to{" "}
                    <code>
                      urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress
                    </code>{" "}
                    and map IdP groups to Zentinelle RBAC roles (
                    <code>admin</code>, <code>security_policy_author</code>,{" "}
                    <code>approver</code>, <code>incident_responder</code>,{" "}
                    <code>finops_analyst</code>, <code>auditor</code>,{" "}
                    <code>viewer</code>).
                  </li>
                  <li>
                    Authenticate SCIM 2.0 requests using a tenant-scoped bearer
                    token configured in your IdP provisioning connector.
                  </li>
                  <li>
                    Deactivating a user via SCIM <code>PATCH /Users/:id</code>{" "}
                    immediately revokes their active tenant memberships.
                  </li>
                </ul>
              </div>
            </Panel>
          </Section>
        </TabsContent>

        <TabsContent value="workload" className="grid gap-6">
          <Section
            title="Short-lived enrollment tokens"
            description="Mint single-use, time-bounded tokens for bootstrapping new agent workloads without long-lived static secrets."
          >
            <Panel className="grid gap-4 p-4">
              {mintError && (
                <div
                  role="alert"
                  className="rounded-lg border border-danger-border bg-danger/5 p-3 text-sm text-danger"
                >
                  {mintError}
                </div>
              )}

              {mintedToken && (
                <div
                  role="status"
                  className="grid gap-2 rounded-lg border border-warning-border bg-warning/5 p-4"
                >
                  <p className="text-sm font-medium">
                    Copy this enrollment token now — it is shown only once.
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Prefix: <code>{mintedToken.token_prefix}</code> · Max uses:{" "}
                    {mintedToken.max_uses} · Expires:{" "}
                    {formatDate(mintedToken.expires_at, "—")}
                    {mintedToken.allowed_agent_types.length > 0 &&
                      ` · Agent types: ${mintedToken.allowed_agent_types.join(", ")}`}
                  </p>
                  <CopyField
                    label="Copy enrollment token"
                    value={mintedToken.token}
                  />
                  <div>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => setMintedToken(null)}
                    >
                      I have copied it
                    </Button>
                  </div>
                </div>
              )}

              <form
                onSubmit={(e) => void handleMintToken(e)}
                className="grid gap-4 sm:grid-cols-2"
              >
                <Field
                  label="Label"
                  hint="Optional description of the target workload."
                >
                  <Input
                    value={tokenLabel}
                    onChange={(e) => setTokenLabel(e.target.value)}
                    placeholder="eks-prod-workers"
                  />
                </Field>
                <Field
                  label="Allowed agent types"
                  hint="Comma-separated allowlist; leave blank to allow any agent type."
                >
                  <Input
                    value={agentTypes}
                    onChange={(e) => setAgentTypes(e.target.value)}
                    placeholder="langgraph, crewai"
                  />
                </Field>
                <Field
                  label="TTL (minutes)"
                  hint="1 to 1440 minutes (default 15)."
                >
                  <Input
                    type="number"
                    min={1}
                    max={1440}
                    step={1}
                    value={ttlMinutes}
                    onChange={(e) => setTtlMinutes(e.target.value)}
                  />
                </Field>
                <Field label="Max uses" hint="Single-use (1) is recommended.">
                  <Input
                    type="number"
                    min={1}
                    step={1}
                    value={maxUses}
                    onChange={(e) => setMaxUses(e.target.value)}
                  />
                </Field>
                <div className="sm:col-span-2">
                  <Button type="submit" disabled={minting}>
                    {minting ? "Minting…" : "Mint enrollment token"}
                  </Button>
                </div>
              </form>
            </Panel>
          </Section>

          <Section
            title="Cryptographic workload attestation"
            description="Agents can register secretlessly by posting native platform identity proofs to the attestation endpoint."
          >
            <Panel className="grid gap-4 p-4">
              <div className="grid gap-2">
                <p className="text-xs font-medium text-muted-foreground">
                  Attestation Endpoint (POST)
                </p>
                <CopyField
                  label="Copy attestation endpoint"
                  value={examples.endpoint}
                />
              </div>

              <div className="grid gap-3">
                <div className="grid gap-1.5">
                  <p className="text-xs font-medium">
                    Kubernetes Projected ServiceAccount JWT (<code>k8s_sa</code>
                    )
                  </p>
                  <CopyField
                    label="Copy Kubernetes attestation example"
                    value={examples.k8s}
                  />
                </div>
                <div className="grid gap-1.5">
                  <p className="text-xs font-medium">
                    SPIFFE / SPIRE JWT-SVID (<code>spiffe_jwt</code>)
                  </p>
                  <CopyField
                    label="Copy SPIFFE attestation example"
                    value={examples.spiffe}
                  />
                </div>
                <div className="grid gap-1.5">
                  <p className="text-xs font-medium">
                    AWS IAM STS GetCallerIdentity (<code>aws_sts</code>)
                  </p>
                  <CopyField
                    label="Copy AWS STS attestation example"
                    value={examples.aws}
                  />
                </div>
              </div>
            </Panel>
          </Section>
        </TabsContent>
      </Tabs>
    </PageFrame>
  );
}
