"""
Zentinelle API URL routing.

Agent governance and compliance endpoints:

Agent-facing REST endpoints:
- POST /api/zentinelle/v1/register
- POST /api/zentinelle/v1/deregister
- GET  /api/zentinelle/v1/config/{agent_id}
- GET  /api/zentinelle/v1/secrets
- GET  /api/zentinelle/v1/secrets/{agent_id}
- POST /api/zentinelle/v1/events
- POST /api/zentinelle/v1/heartbeat
- POST /api/zentinelle/v1/evaluate
- POST /api/zentinelle/v1/gateway/provider-key   (gateway credential + agent key)
- POST /api/zentinelle/v1/astrolift/connect      (one-time enrollment code)
- POST /api/zentinelle/v1/astrolift/enrollment-codes  (bootstrap secret proof: the agent mints a code)
- GET  /api/zentinelle/v1/astrolift/install      (Astrolift install credential)
- POST /api/zentinelle/v1/astrolift/clusters     (Astrolift install credential)
- POST /api/zentinelle/v1/astrolift/clusters/{cluster_id}/rotate
- DELETE /api/zentinelle/v1/astrolift/clusters/{cluster_id}
- DELETE /api/zentinelle/v1/astrolift/install
- POST /api/zentinelle/v1/astrolift/clusters/{cluster_id}/heartbeat   (gateway credential)
- POST /api/zentinelle/v1/astrolift/agents      (install credential: a task's agent key)
- POST /api/zentinelle/v1/astrolift/agents/{agent_id}/renew
- DELETE /api/zentinelle/v1/astrolift/agents/{agent_id}
- GET  /api/zentinelle/v1/astrolift/usage       (install credential: its agents' usage)
- GET  /api/zentinelle/v1/astrolift/policies
- GET  /api/zentinelle/v1/astrolift/audit
- GET  /api/zentinelle/v1/astrolift/health      (install credential: its health card)
- GET  /api/zentinelle/v1/approvals/requests/{request_id}   (poll a held action)
- GET  /api/zentinelle/v1/effective-policy/{user_id}
- GET  /api/zentinelle/v1/prompts
- GET  /api/zentinelle/v1/prompts/{service}

Compliance & Content Scanning endpoints:
- POST /api/zentinelle/v1/scan
- POST /api/zentinelle/v1/scan/async
- GET  /api/zentinelle/v1/scan/{scan_id}
- GET  /api/zentinelle/v1/violations
- GET  /api/zentinelle/v1/alerts
- POST /api/zentinelle/v1/alerts/{alert_id}/acknowledge
- POST /api/zentinelle/v1/alerts/{alert_id}/resolve
- POST /api/zentinelle/v1/interaction
- GET  /api/zentinelle/v1/agent/{agent_id}/summary   (service key, Astrolift card)

AI Assistant endpoints:
- POST /api/zentinelle/v1/assistant/chat

Compliance Export endpoints:
- GET /api/zentinelle/v1/export/violations.csv
- GET /api/zentinelle/v1/export/compliance-report.csv
- GET /api/zentinelle/v1/export/summary.json

SIEM & Retention endpoints:
- GET /api/zentinelle/v1/audit/export/
- GET /api/zentinelle/v1/retention/status/

Risk register endpoints:
- GET /api/zentinelle/v1/risks/trend

Note: Deployment operations and provisioner callbacks have moved to:
- /api/deployments/v1/...
"""
from django.urls import path

from zentinelle.api.views import (AcknowledgeAlertView, AgentControlView,
                                  AgentSummaryView, AlertsListView,
                                  AsyncScanView, AuditChainVerifyView,
                                  AuditExportView, BrocsControlMapView,
                                  BudgetShowbackView,
                                  ComplianceReportSummaryView, ConfigView,
                                  ControlEvidenceView, DeregisterView,
                                  EffectivePolicyView, EvaluateView,
                                  EventsView, ExportComplianceReportCSVView,
                                  ExportViolationsCSVView, HeartbeatView,
                                  IncidentCommentView, IncidentDetailView,
                                  IncidentEvidenceView, IncidentListView,
                                  LogInteractionView,
                                  ModelRouteCanaryRollbackView,
                                  ModelRouteCanaryView,
                                  PolicyChangeAcknowledgementView,
                                  PolicyChangeSetListView,
                                  PolicyChangeSetTransitionView,
                                  PolicyCopilotDiffView,
                                  PolicyCopilotDraftView,
                                  PolicyCopilotExplainView,
                                  PolicyCopilotStageView,
                                  PolicyCopilotStatusView, PolicyDiffView,
                                  PolicyHistoryListView, PrivacyEraseView,
                                  PrivacyRestoreView, RegisterView,
                                  ReportCreateView, ReportDownloadView,
                                  ReportStatusView, ResolveAlertView,
                                  RetentionStatusView, RiskTrendView,
                                  ScanContentView, ScanResultView, SecretsView,
                                  SystemPromptsView,
                                  TelemetryDeliveryHealthView,
                                  ViolationsListView)
from zentinelle.api.views.ai_bom import AIBomView
from zentinelle.api.views.approval_chatops import (ApprovalChatOpsPreviewView,
                                                   ApprovalQuorumEvaluateView)
from zentinelle.api.views.approvals import (ApprovalIssueView,
                                            ApprovalRequestDecisionView,
                                            ApprovalRequestListView,
                                            ApprovalRequestLookupView,
                                            ApprovalRequestStatusView)
from zentinelle.api.views.assistant import (AssistantChatView,
                                            AssistantExecuteToolView)
from zentinelle.api.views.assistant_models import (AssistantModelsBulkView,
                                                   AssistantModelsListView,
                                                   AssistantModelsToggleView)
from zentinelle.api.views.assistant_providers import AssistantProvidersView
from zentinelle.api.views.astrolift_agent_policy import (
    AstroliftAgentApprovalView, AstroliftAgentEvaluateView)
from zentinelle.api.views.astrolift_clusters import (
    AstroliftAgentEnrollmentCodeView, AstroliftAgentRenewView,
    AstroliftAgentsView, AstroliftAgentView, AstroliftClusterAdminView,
    AstroliftClusterHeartbeatView, AstroliftClusterRotateAdminView,
    AstroliftClusterRotateView, AstroliftClustersView, AstroliftClusterView,
    AstroliftConnectView, AstroliftEnrollmentCodeView,
    AstroliftInstallAdminView, AstroliftInstallView, AstroliftSettingsView)
from zentinelle.api.views.astrolift_enforcement import (
    AstroliftEnforcementOutcomeView, AstroliftEnforcementView)
from zentinelle.api.views.astrolift_reads import (AstroliftAuditView,
                                                  AstroliftHealthView,
                                                  AstroliftPoliciesView,
                                                  AstroliftUsageView)
from zentinelle.api.views.atlas import AtlasControlMapView
from zentinelle.api.views.audit_integrity import (GdprDsarExportView,
                                                  WormCheckpointView)
from zentinelle.api.views.auth import (AuthConfigView, CSRFTokenView,
                                       LoginView, LogoutView, MeView)
from zentinelle.api.views.capabilities import CapabilitiesView
from zentinelle.api.views.delegation import DelegationIssueView
from zentinelle.api.views.effectiveness import (AgentEffectivenessView,
                                                FleetEffectivenessView,
                                                FunctionalAssertionView)
from zentinelle.api.views.finops_insights import (FinOpsInsightsView,
                                                  IngestMeteringView)
from zentinelle.api.views.focus_export import FocusExportView
from zentinelle.api.views.gateway_provider_key import GatewayProviderKeyView
from zentinelle.api.views.health import HealthView, ReadyView
from zentinelle.api.views.identity import (EnrollmentTokenCreateView,
                                           IdentityTenantsView,
                                           IdentityTenantSwitchView,
                                           MFADisableView, MFAEnrollView,
                                           MFAVerifyView, SAMLACSView,
                                           SAMLLoginView, SAMLMetadataView,
                                           WorkloadAttestView)
from zentinelle.api.views.llm_provider_keys import (LLMProviderKeyDeleteView,
                                                    LLMProviderKeysView)
from zentinelle.api.views.loop_siem import LoopCheckView, SiemExportView
from zentinelle.api.views.metrics import PrometheusMetricsView
from zentinelle.api.views.operator import OperatorAgentView, OperatorPolicyView
from zentinelle.api.views.otlp import OtlpTracesView
from zentinelle.api.views.password import ChangePasswordView
from zentinelle.api.views.policy_gitops import (PolicyManifestApplyView,
                                                PolicyManifestDiffView,
                                                PolicyManifestSimulateView,
                                                PolicyManifestView)
from zentinelle.api.views.pseudonymize import (PseudonymizeRestoreView,
                                               PseudonymizeView)
from zentinelle.api.views.runtime_settings import (
    RuntimeSettingsChangesView, RuntimeSettingsChangeTransitionView,
    RuntimeSettingsRollbackView, RuntimeSettingsView)
from zentinelle.api.views.scim import (SCIMGroupsView, SCIMUserDetailView,
                                       SCIMUsersView)
from zentinelle.api.views.security_testing import (IndirectInjectionScanView,
                                                   RedTeamRunView)
from zentinelle.api.views.session_evidence import (SessionEvidenceView,
                                                   SessionListView)
from zentinelle.api.views.traces import TraceDetailView, TraceListView
from zentinelle.auth.oidc import OIDCCallbackView, OIDCLoginView

app_name = 'zentinelle'

urlpatterns = [
    # Platform health (Kubernetes probes)
    path('health', HealthView.as_view(), name='health'),
    path('ready', ReadyView.as_view(), name='ready'),
    path('metrics', PrometheusMetricsView.as_view(), name='prometheus-metrics'),
    path('telemetry/health', TelemetryDeliveryHealthView.as_view(), name='telemetry-health'),
    path('capabilities', CapabilitiesView.as_view(), name='capabilities'),

    # Portal auth (session-based, httpOnly cookies)
    path('approvals', ApprovalIssueView.as_view(), name='approval-issue'),
    path('approvals/chatops/preview', ApprovalChatOpsPreviewView.as_view(), name='approval-chatops-preview'),
    path('approvals/quorum/evaluate', ApprovalQuorumEvaluateView.as_view(), name='approval-quorum-evaluate'),
    # Held actions (#377): the requesting agent polls; operators list and decide.
    path('approvals/requests', ApprovalRequestListView.as_view(), name='approval-request-list'),
    path('approvals/requests/lookup', ApprovalRequestLookupView.as_view(), name='approval-request-lookup'),
    path('approvals/requests/<uuid:request_id>', ApprovalRequestStatusView.as_view(), name='approval-request'),
    path('approvals/requests/<uuid:request_id>/decision', ApprovalRequestDecisionView.as_view(),
         name='approval-request-decision'),
    path('auth/config', AuthConfigView.as_view(), name='auth-config'),
    path('auth/csrf', CSRFTokenView.as_view(), name='auth-csrf'),
    path('auth/login', LoginView.as_view(), name='auth-login'),
    path('auth/logout', LogoutView.as_view(), name='auth-logout'),
    path('auth/me', MeView.as_view(), name='auth-me'),
    path('auth/change-password', ChangePasswordView.as_view(), name='auth-change-password'),
    path('auth/oidc/login', OIDCLoginView.as_view(), name='auth-oidc-login'),
    path('auth/oidc/callback', OIDCCallbackView.as_view(), name='auth-oidc-callback'),

    # Enterprise identity: multi-tenant switching, SAML 2.0, TOTP MFA, enrollment & attestation (#585)
    path('identity/tenants', IdentityTenantsView.as_view(), name='identity-tenants'),
    path('identity/tenants/switch', IdentityTenantSwitchView.as_view(), name='identity-tenant-switch'),
    path('identity/saml/<str:tenant_id>/metadata', SAMLMetadataView.as_view(), name='identity-saml-metadata'),
    path('identity/saml/<str:tenant_id>/login', SAMLLoginView.as_view(), name='identity-saml-login'),
    path('identity/saml/<str:tenant_id>/acs', SAMLACSView.as_view(), name='identity-saml-acs'),
    path('identity/mfa/enroll', MFAEnrollView.as_view(), name='identity-mfa-enroll'),
    path('identity/mfa/verify', MFAVerifyView.as_view(), name='identity-mfa-verify'),
    path('identity/mfa/disable', MFADisableView.as_view(), name='identity-mfa-disable'),
    path('identity/enrollment-tokens', EnrollmentTokenCreateView.as_view(), name='identity-enrollment-tokens'),
    path('identity/attest', WorkloadAttestView.as_view(), name='identity-attest'),

    # SCIM 2.0 provisioning (#585)
    path('scim/v2/Users', SCIMUsersView.as_view(), name='scim-users'),
    path('scim/v2/Users/<str:user_id>', SCIMUserDetailView.as_view(), name='scim-user-detail'),
    path('scim/v2/Groups', SCIMGroupsView.as_view(), name='scim-groups'),

    # AI assistant (portal, session-authenticated)
    path('assistant/chat', AssistantChatView.as_view(), name='assistant-chat'),
    path('assistant/execute-tool', AssistantExecuteToolView.as_view(), name='assistant-execute-tool'),
    path('assistant/providers', AssistantProvidersView.as_view(), name='assistant-providers'),
    path('assistant/models', AssistantModelsListView.as_view(), name='assistant-models-list'),
    path('assistant/models/toggle', AssistantModelsToggleView.as_view(), name='assistant-models-toggle'),
    path('assistant/models/bulk', AssistantModelsBulkView.as_view(), name='assistant-models-bulk'),

    # LLM provider key management (encrypted at rest, per-tenant)
    path('settings/llm-providers', LLMProviderKeysView.as_view(), name='llm-provider-keys'),
    path('settings/llm-providers/<str:provider>', LLMProviderKeyDeleteView.as_view(), name='llm-provider-key-delete'),
    # Connected Astrolift installs and clusters (#389)
    path('settings/astrolift', AstroliftSettingsView.as_view(), name='astrolift-settings'),
    path('settings/astrolift/enrollment-codes', AstroliftEnrollmentCodeView.as_view(),
         name='astrolift-enrollment-codes'),
    path('settings/astrolift/installs/<uuid:install_id>', AstroliftInstallAdminView.as_view(),
         name='astrolift-install-admin'),
    path('settings/astrolift/clusters/<uuid:cluster_id>', AstroliftClusterAdminView.as_view(),
         name='astrolift-cluster-admin'),
    path('settings/astrolift/clusters/<uuid:cluster_id>/rotate', AstroliftClusterRotateAdminView.as_view(),
         name='astrolift-cluster-rotate-admin'),
    path('settings/runtime', RuntimeSettingsView.as_view(), name='runtime-settings'),
    path('settings/runtime/rollback', RuntimeSettingsRollbackView.as_view(), name='runtime-settings-rollback'),
    path('settings/runtime/changes', RuntimeSettingsChangesView.as_view(), name='runtime-settings-changes'),
    path('settings/runtime/changes/<uuid:change_id>/transition', RuntimeSettingsChangeTransitionView.as_view(), name='runtime-settings-change-transition'),
    path('policy-copilot/status', PolicyCopilotStatusView.as_view(), name='policy-copilot-status'),
    path('policy-copilot/draft', PolicyCopilotDraftView.as_view(), name='policy-copilot-draft'),
    path('policy-copilot/explain', PolicyCopilotExplainView.as_view(), name='policy-copilot-explain'),
    path('policy-copilot/diff', PolicyCopilotDiffView.as_view(), name='policy-copilot-diff'),
    path('policy-copilot/stage', PolicyCopilotStageView.as_view(), name='policy-copilot-stage'),
    path('threats/atlas', AtlasControlMapView.as_view(), name='atlas-control-map'),
    path('evidence/controls', ControlEvidenceView.as_view(), name='control-evidence'),
    path('budgets/showback', BudgetShowbackView.as_view(), name='budget-showback'),
    path('finops/focus', FocusExportView.as_view(), name='finops-focus-export'),
    path('finops/insights', FinOpsInsightsView.as_view(), name='finops-insights'),
    path('finops/metering', IngestMeteringView.as_view(), name='finops-metering'),
    path('effectiveness', FleetEffectivenessView.as_view(), name='fleet-effectiveness'),
    path('effectiveness/assert', FunctionalAssertionView.as_view(), name='functional-assertion'),
    path('agent/<str:agent_id>/effectiveness', AgentEffectivenessView.as_view(), name='agent-effectiveness'),
    path('models/route-canary', ModelRouteCanaryView.as_view(), name='model-route-canary'),
    path('models/route-canary/<uuid:canary_id>/rollback', ModelRouteCanaryRollbackView.as_view(), name='model-route-canary-rollback'),
    path('controls/brocs', BrocsControlMapView.as_view(), name='brocs-control-map'),

    # Token-authenticated operator automation
    path('operator/agents', OperatorAgentView.as_view(), name='operator-agents'),
    path('operator/agents/<slug:agent_id>', OperatorAgentView.as_view(), name='operator-agent'),
    path('operator/policies', OperatorPolicyView.as_view(), name='operator-policies'),
    path('operator/policies/<uuid:policy_id>', OperatorPolicyView.as_view(), name='operator-policy'),

    # Agent-facing endpoints
    path('register', RegisterView.as_view(), name='register'),
    path('deregister', DeregisterView.as_view(), name='deregister'),
    path('config/<str:agent_id>', ConfigView.as_view(), name='config'),
    path('agents/<str:agent_id>/control', AgentControlView.as_view(), name='agent-control'),
    path('secrets', SecretsView.as_view(), name='secrets'),
    path('secrets/<str:agent_id>', SecretsView.as_view(), name='secrets-agent'),
    path('events', EventsView.as_view(), name='events'),
    path('otlp/v1/traces', OtlpTracesView.as_view(), name='otlp-traces'),
    path('traces', TraceListView.as_view(), name='traces-list'),
    path('traces/<str:trace_id>', TraceDetailView.as_view(), name='traces-detail'),
    path('sessions', SessionListView.as_view(), name='sessions-list'),
    path('sessions/<str:session_id>/evidence', SessionEvidenceView.as_view(), name='session-evidence'),
    path('astrolift/agents/<str:agent_id>/enforcements', AstroliftEnforcementView.as_view(), name='astrolift-enforcements'),
    path('astrolift/agents/<str:agent_id>/enforcements/<uuid:action_id>/outcome', AstroliftEnforcementOutcomeView.as_view(), name='astrolift-enforcement-outcome'),
    path('astrolift/agents/<str:agent_id>/evaluate', AstroliftAgentEvaluateView.as_view(), name='astrolift-agent-evaluate'),
    path('astrolift/agents/<str:agent_id>/approvals/<uuid:request_id>/decision', AstroliftAgentApprovalView.as_view(), name='astrolift-agent-approval'),
    path('heartbeat', HeartbeatView.as_view(), name='heartbeat'),
    path('evaluate', EvaluateView.as_view(), name='evaluate'),
    path('pseudonymize', PseudonymizeView.as_view(), name='pseudonymize'),
    path('pseudonymize/restore', PseudonymizeRestoreView.as_view(), name='pseudonymize-restore'),
    path('delegation/issue', DelegationIssueView.as_view(), name='delegation-issue'),
    # The Go gateway reads the agent's tenant's stored provider key (#380).
    path('gateway/provider-key', GatewayProviderKeyView.as_view(), name='gateway-provider-key'),

    # Astrolift installs register their clusters' gateways (#389).
    path('astrolift/connect', AstroliftConnectView.as_view(), name='astrolift-connect'),
    path('astrolift/enrollment-codes', AstroliftAgentEnrollmentCodeView.as_view(),
         name='astrolift-agent-enrollment-codes'),
    path('astrolift/install', AstroliftInstallView.as_view(), name='astrolift-install'),
    path('astrolift/clusters', AstroliftClustersView.as_view(), name='astrolift-clusters'),
    path('astrolift/clusters/<str:cluster_id>', AstroliftClusterView.as_view(), name='astrolift-cluster'),
    path('astrolift/clusters/<str:cluster_id>/rotate', AstroliftClusterRotateView.as_view(),
         name='astrolift-cluster-rotate'),
    path('astrolift/clusters/<str:cluster_id>/heartbeat', AstroliftClusterHeartbeatView.as_view(),
         name='astrolift-cluster-heartbeat'),
    # ...and mint a short-lived agent key per task or box (#400).
    path('astrolift/agents', AstroliftAgentsView.as_view(), name='astrolift-agents'),
    path('astrolift/agents/<slug:agent_id>', AstroliftAgentView.as_view(), name='astrolift-agent'),
    path('astrolift/agents/<slug:agent_id>/renew', AstroliftAgentRenewView.as_view(),
         name='astrolift-agent-renew'),
    # ...and read back their agents' usage, policies and audit records (#390).
    path('astrolift/usage', AstroliftUsageView.as_view(), name='astrolift-usage'),
    path('astrolift/policies', AstroliftPoliciesView.as_view(), name='astrolift-policies'),
    path('astrolift/audit', AstroliftAuditView.as_view(), name='astrolift-audit-read'),
    # ...and the health card's counts, budgets, gateways and version (astrolift-app#2436).
    path('astrolift/health', AstroliftHealthView.as_view(), name='astrolift-health'),

    # Policy endpoints
    path('effective-policy', EffectivePolicyView.as_view(), name='effective-policy'),
    path('effective-policy/<str:user_id>', EffectivePolicyView.as_view(), name='effective-policy-user'),
    path('prompts', SystemPromptsView.as_view(), name='prompts'),
    path('prompts/<str:service>', SystemPromptsView.as_view(), name='prompts-service'),

    # Compliance & Content Scanning endpoints
    path('scan', ScanContentView.as_view(), name='scan'),
    path('scan/async', AsyncScanView.as_view(), name='scan-async'),
    path('scan/<uuid:scan_id>', ScanResultView.as_view(), name='scan-result'),
    path('violations', ViolationsListView.as_view(), name='violations'),
    path('alerts', AlertsListView.as_view(), name='alerts'),
    path('alerts/<uuid:alert_id>/acknowledge', AcknowledgeAlertView.as_view(), name='alert-acknowledge'),
    path('alerts/<uuid:alert_id>/resolve', ResolveAlertView.as_view(), name='alert-resolve'),
    path('interaction', LogInteractionView.as_view(), name='interaction'),

    # Astrolift integration — service-key authenticated, tenant-scoped
    path('agent/<slug:agent_id>/summary', AgentSummaryView.as_view(), name='agent-summary'),

    # Compliance export endpoints
    path('compliance/ai-bom', AIBomView.as_view(), name='compliance-ai-bom'),
    path('compliance/worm-checkpoint', WormCheckpointView.as_view(), name='compliance-worm-checkpoint'),
    path('compliance/dsar', GdprDsarExportView.as_view(), name='compliance-dsar'),
    path('export/violations.csv', ExportViolationsCSVView.as_view(), name='export-violations-csv'),
    path('export/compliance-report.csv', ExportComplianceReportCSVView.as_view(), name='export-compliance-csv'),
    path('export/summary.json', ComplianceReportSummaryView.as_view(), name='export-summary'),

    # Audit chain verification
    path('audit/verify', AuditChainVerifyView.as_view(), name='audit-verify'),

    # SIEM audit export
    path('audit/export/', AuditExportView.as_view(), name='audit-export'),

    # Observability: runaway loop detection & SIEM event export (#591)
    path('observability/loop-check', LoopCheckView.as_view(), name='observability-loop-check'),
    path('observability/export/siem', SiemExportView.as_view(), name='observability-siem-export'),

    # Security testing: indirect prompt-injection scan (#582) & adversarial red-teaming (#592)
    path('security/scan-indirect', IndirectInjectionScanView.as_view(), name='security-scan-indirect'),
    path('security/red-team', RedTeamRunView.as_view(), name='security-red-team'),

    # Retention status
    path('retention/status/', RetentionStatusView.as_view(), name='retention-status'),
    path('retention/erase', PrivacyEraseView.as_view(), name='retention-erase'),
    path('retention/restore', PrivacyRestoreView.as_view(), name='retention-restore'),

    # Risk register trend
    path('risks/trend', RiskTrendView.as_view(), name='risks-trend'),

    # Policy-as-Code GitOps & Shadow Simulator (#589)
    path('policies/manifest', PolicyManifestView.as_view(), name='policy-manifest'),
    path('policies/manifest/diff', PolicyManifestDiffView.as_view(), name='policy-manifest-diff'),
    path('policies/manifest/apply', PolicyManifestApplyView.as_view(), name='policy-manifest-apply'),
    path('policies/manifest/simulate', PolicyManifestSimulateView.as_view(), name='policy-manifest-simulate'),

    # Policy version history & diff
    path('policies/<uuid:policy_id>/history/', PolicyHistoryListView.as_view(), name='policy-history'),
    path('policies/<uuid:policy_id>/diff/', PolicyDiffView.as_view(), name='policy-diff'),
    path('policy-changes', PolicyChangeSetListView.as_view(), name='policy-change-list'),
    path('policy-changes/<uuid:change_id>/transition', PolicyChangeSetTransitionView.as_view(), name='policy-change-transition'),
    path('policy-changes/<uuid:change_id>/acknowledge', PolicyChangeAcknowledgementView.as_view(), name='policy-change-acknowledge'),

    # Incident management
    path('incidents/', IncidentListView.as_view(), name='incident-list'),
    path('incidents/<uuid:incident_id>/', IncidentDetailView.as_view(), name='incident-detail'),
    path('incidents/<uuid:incident_id>/evidence/', IncidentEvidenceView.as_view(), name='incident-evidence'),
    path('incidents/<uuid:incident_id>/comments/', IncidentCommentView.as_view(), name='incident-comments'),

    # Compliance report export
    path('reports/', ReportCreateView.as_view(), name='report-create'),
    path('reports/<int:report_id>/', ReportStatusView.as_view(), name='report-status'),
    path('reports/<int:report_id>/download/', ReportDownloadView.as_view(), name='report-download'),
]
