"""
Agent delegation chain evaluator.

Enforces trust boundaries when one agent spawns or delegates to another.
Prevents permission escalation, trust spoofing, and recursive spawn attacks.

This is the enforcement side of multi-agent trust (issue #21 / #581).
Tokens are issued via: zentinelle.utils.delegation_tokens.issue_delegation_token()
"""
import fnmatch
import logging
from typing import Any, Dict, List, Optional

from zentinelle.models import Policy
from zentinelle.services.evaluators.base import (BasePolicyEvaluator,
                                                 PolicyResult)
from zentinelle.utils.delegation_tokens import (SIGNING_SALT, TRUST_LEVELS,
                                                DelegationTokenError,
                                                verify_delegation_token)

logger = logging.getLogger(__name__)

# Delegation token validity: 1 hour (shorter than capability approvals)
DELEGATION_TOKEN_MAX_AGE = 60 * 60


class AgentDelegationEvaluator(BasePolicyEvaluator):
    """
    Evaluates agent_delegation policies.

    Config schema:
    {
        "max_delegation_depth": 3,
        "require_signed_delegation_token": true,
        "child_cannot_exceed_parent_trust": true,
        "allowed_parent_agents": [],        # [] = any parent allowed
        "blocked_parent_agents": [],
        "trust_level_degradation": 1,       # trust drops N levels per hop
        "min_trust_level": "restricted"     # deny if effective trust < this
    }

    Context keys:
        "parent_agent_id"        str   — agent_id of the spawning agent
        "delegation_depth"       int   — hops from the root agent (0 = root)
        "delegation_chain"       list  — list of agent_ids from root to parent
        "delegation_token"       str   — signed token issued by parent
        "parent_trust_level"     str   — trust level of the parent agent
        "requested_trust_level"  str   — trust level the child is claiming
    """

    def evaluate(
        self,
        policy: Policy,
        action: str,
        user_id: Optional[str],
        context: Dict[str, Any],
        dry_run: bool = False,
    ) -> PolicyResult:
        config = policy.config
        warnings = []

        parent_agent_id = context.get('parent_agent_id')
        delegation_depth = context.get('delegation_depth', 0)
        delegation_chain: List[str] = context.get('delegation_chain', [])
        parent_trust_level = context.get('parent_trust_level', 'standard')
        requested_trust_level = context.get('requested_trust_level', 'standard')
        token = context.get('delegation_token')

        # 0. Cryptographic delegation token verification (#581).
        # When a delegation_token is present, always verify it and replace
        # untrusted caller-supplied claims with the signed token claims.
        if token is not None and token != '':
            expected_tenant_id = str(
                context.get('_tenant_id') or getattr(policy, 'tenant_id', '') or ''
            )
            token_result, claims = self._validate_delegation_token(
                token=token,
                expected_tenant_id=expected_tenant_id,
                claimed_parent_agent_id=parent_agent_id,
                agent_id=context.get('_agent_id'),
                policy_id=str(policy.id),
            )
            if not token_result.passed:
                return token_result

            parent_agent_id = claims['parent_agent_id']
            parent_trust_level = claims.get('parent_trust_level', 'standard')
            delegation_chain = claims.get('delegation_chain', [])
            delegation_depth = claims.get('delegation_depth', 0)

            token_max_depth = claims.get('max_depth')
            if token_max_depth is not None and delegation_depth > token_max_depth:
                return PolicyResult(
                    passed=False,
                    message=(
                        f"Delegation depth {delegation_depth} exceeds the token's "
                        f"authorized max depth of {token_max_depth}."
                    ),
                )

            token_allowed_tools = claims.get('allowed_tools')
            if token_allowed_tools is not None:
                requested_tool = context.get('tool') or context.get('tool_name')
                if isinstance(requested_tool, str) and requested_tool:
                    if not any(
                        requested_tool == pattern or fnmatch.fnmatch(requested_tool, pattern)
                        for pattern in token_allowed_tools
                    ):
                        return PolicyResult(
                            passed=False,
                            message=(
                                f"Tool '{requested_tool}' is not permitted by delegation "
                                "token allowed_tools."
                            ),
                        )
        elif config.get('require_signed_delegation_token', False) and parent_agent_id:
            return PolicyResult(
                passed=False,
                message=(
                    f"Policy '{policy.name}' requires a signed delegation token "
                    "from the parent agent. No token provided."
                ),
            )

        # 1. Max delegation depth
        max_depth = config.get('max_delegation_depth', 3)
        if delegation_depth > max_depth:
            return PolicyResult(
                passed=False,
                message=(
                    f"Delegation depth {delegation_depth} exceeds maximum of "
                    f"{max_depth} allowed by policy '{policy.name}'. "
                    "Agent spawn chain is too deep."
                ),
            )

        # 2. Blocked parent agents
        blocked_parents = config.get('blocked_parent_agents', [])
        if parent_agent_id and parent_agent_id in blocked_parents:
            return PolicyResult(
                passed=False,
                message=(
                    f"Parent agent '{parent_agent_id}' is blocked from delegating "
                    f"under policy '{policy.name}'."
                ),
            )

        # 3. Allowed parent agents allowlist
        allowed_parents = config.get('allowed_parent_agents', [])
        if allowed_parents and parent_agent_id:
            if parent_agent_id not in allowed_parents:
                return PolicyResult(
                    passed=False,
                    message=(
                        f"Parent agent '{parent_agent_id}' is not in the allowed "
                        f"delegator list for policy '{policy.name}'."
                    ),
                )

        # 4. Circular delegation detection
        if parent_agent_id and parent_agent_id in delegation_chain:
            return PolicyResult(
                passed=False,
                message=(
                    f"Circular delegation detected: agent '{parent_agent_id}' "
                    "already appears in the delegation chain."
                ),
            )

        # 5. Trust level — child cannot exceed parent
        if config.get('child_cannot_exceed_parent_trust', True):
            parent_idx = TRUST_LEVELS.index(parent_trust_level) if parent_trust_level in TRUST_LEVELS else 1
            requested_idx = TRUST_LEVELS.index(requested_trust_level) if requested_trust_level in TRUST_LEVELS else 1
            if requested_idx > parent_idx:
                return PolicyResult(
                    passed=False,
                    message=(
                        f"Child agent cannot claim trust level '{requested_trust_level}' — "
                        f"parent trust level is '{parent_trust_level}'. "
                        "Trust cannot be elevated through delegation."
                    ),
                )

        # 6. Trust level degradation
        degradation = config.get('trust_level_degradation', 0)
        if degradation and parent_trust_level in TRUST_LEVELS:
            parent_idx = TRUST_LEVELS.index(parent_trust_level)
            effective_idx = max(0, parent_idx - degradation)
            effective_trust = TRUST_LEVELS[effective_idx]

            min_trust = config.get('min_trust_level', 'restricted')
            min_idx = TRUST_LEVELS.index(min_trust) if min_trust in TRUST_LEVELS else 0
            if effective_idx < min_idx:
                return PolicyResult(
                    passed=False,
                    message=(
                        f"Effective trust level after {delegation_depth} delegation hop(s) "
                        f"is '{effective_trust}', below minimum required '{min_trust}' "
                        f"for policy '{policy.name}'."
                    ),
                )
            if effective_trust != requested_trust_level:
                warnings.append(
                    f"Effective trust level is '{effective_trust}' after degradation "
                    f"(requested '{requested_trust_level}')."
                )

        if delegation_depth > 0:
            warnings.append(
                f"Delegated agent operating at depth {delegation_depth} "
                f"(chain length: {len(delegation_chain)})."
            )

        return PolicyResult(passed=True, warnings=warnings)

    def _validate_delegation_token(
        self,
        token: str,
        expected_tenant_id: str,
        claimed_parent_agent_id: Optional[str],
        agent_id: Optional[str],
        policy_id: str,
    ):
        """Verify a cryptographic delegation token and check agent/policy bindings."""
        try:
            claims = verify_delegation_token(
                token,
                expected_tenant_id=expected_tenant_id,
                max_age=DELEGATION_TOKEN_MAX_AGE,
            )
        except DelegationTokenError as exc:
            return PolicyResult(passed=False, message=str(exc)), None

        token_parent = claims.get('parent_agent_id')
        if claimed_parent_agent_id and token_parent != claimed_parent_agent_id:
            return (
                PolicyResult(
                    passed=False,
                    message=(
                        f"Delegation token was issued by '{token_parent}', "
                        f"not '{claimed_parent_agent_id}'."
                    ),
                ),
                None,
            )

        token_child = claims.get('child_agent_id')
        if token_child and agent_id and token_child != agent_id:
            return (
                PolicyResult(
                    passed=False,
                    message=(
                        f"Delegation token was issued for child agent '{token_child}', "
                        f"not '{agent_id}'."
                    ),
                ),
                None,
            )

        token_policy = claims.get('policy_id') or claims.get('policy')
        if token_policy and str(token_policy) != policy_id:
            return (
                PolicyResult(
                    passed=False,
                    message="Delegation token was issued for a different policy.",
                ),
                None,
            )

        logger.info(
            "Delegation token validated: parent=%s depth=%d salt=%s",
            token_parent,
            claims.get('delegation_depth', 0),
            SIGNING_SALT,
        )
        return PolicyResult(passed=True), claims
