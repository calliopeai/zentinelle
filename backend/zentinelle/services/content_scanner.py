"""
Content Scanning Service.

Provides configurable content scanning for:
- Secret/credential detection
- PII/PHI detection
- Custom pattern matching
- Prompt injection detection
- Jailbreak attempt detection
- Cost/usage threshold monitoring

Supports both real-time (inline) and async (background) scanning modes.
"""
import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from django.utils import timezone

from zentinelle.models import (AgentEndpoint, ComplianceAlert, ContentRule,
                               ContentScan, ContentViolation)
from zentinelle.models.actions import (LEGACY_ENFORCEMENT_FOR_ACTION,
                                       SEVERITY_ORDER, Action)

# How a rule's decided action reaches the legacy `action` of a scan, whose
# precedence is block, then warn, then redact. Log, alert and a rule's own
# require_approval had no effect there before #396 and still have none;
# `enforcement` carries them. Escalation into require_approval reads as block
# (ContentScanner._legacy_action).
LEGACY_SCAN_ACTION = {
    Action.BLOCK: 'block',
    Action.WARN: 'warn',
    Action.STEER: 'warn',
    Action.REDACT: 'redact',
}

logger = logging.getLogger(__name__)


@dataclass
class DetectionResult:
    """Result of a single detection check."""
    detected: bool
    rule_type: str
    severity: str
    category: str = ''
    matched_text: str = ''
    matched_pattern: str = ''
    match_start: int = None
    match_end: int = None
    confidence: float = 1.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ScanResult:
    """Complete result of scanning content."""
    has_violations: bool
    violations: List[DetectionResult]
    action: str  # 'allow', 'block', 'warn', 'redact'
    redacted_content: Optional[str] = None
    scan_duration_ms: int = 0
    max_severity: str = None
    # The decided action across matched rules and its fallback chain (#396).
    enforcement: Dict[str, Any] = field(default_factory=dict)


class ContentScanner:
    """
    Main content scanning service.

    Usage:
        scanner = ContentScanner(tenant_id)
        result = scanner.scan(content, user_id, endpoint)

        if result.action == 'block':
            raise ContentBlockedError(result.violations)
        elif result.action == 'redact':
            content = result.redacted_content
    """

    _regex_cache: dict = {}

    def __init__(self, tenant_id):
        self.tenant_id = tenant_id
        self._rules_cache = None
        self._rules_cache_time = None
        self._cache_ttl = timedelta(minutes=5)

    @classmethod
    def _compile_cached(cls, pattern: str):
        compiled = cls._regex_cache.get(pattern)
        if compiled is not None:
            return compiled
        try:
            compiled = re.compile(pattern, re.IGNORECASE)
            if len(cls._regex_cache) < 10000:
                cls._regex_cache[pattern] = compiled
            return compiled
        except re.error as e:
            logger.warning(f"Invalid custom pattern '{pattern}': {e}")
            return None

    def get_effective_rules(
        self,
        user_id: Optional[str] = None,
        endpoint: Optional[AgentEndpoint] = None,
        scan_mode: str = None,
    ) -> List[ContentRule]:
        """
        Get effective content rules for this context.

        Rules are resolved with inheritance:
        Organization → SubOrganization → Deployment → Endpoint → User
        """
        # Check cache
        if self._rules_cache and self._rules_cache_time:
            if timezone.now() - self._rules_cache_time < self._cache_ttl:
                rules = self._rules_cache
                if scan_mode:
                    rules = [r for r in rules if r.scan_mode in [scan_mode, ContentRule.ScanMode.BOTH]]
                return rules

        # Build query
        base_filter = {
            'tenant_id': self.tenant_id,
            'enabled': True,
        }

        # Get all potentially applicable rules
        rules = list(ContentRule.objects.filter(**base_filter).order_by('-priority'))

        # Filter by scope (more specific scopes override broader ones)
        effective_rules = {}

        for rule in rules:
            # Check if rule applies to this context
            if not self._rule_applies(rule, user_id, endpoint):
                continue

            # Use rule_type as key - more specific scope wins
            key = rule.rule_type
            existing = effective_rules.get(key)

            if existing is None:
                effective_rules[key] = rule
            elif self._is_more_specific(rule, existing):
                effective_rules[key] = rule

        result = list(effective_rules.values())

        # Cache results
        self._rules_cache = result
        self._rules_cache_time = timezone.now()

        # Filter by scan mode if specified
        if scan_mode:
            result = [r for r in result if r.scan_mode in [scan_mode, ContentRule.ScanMode.BOTH]]

        return result

    def _rule_applies(
        self,
        rule: ContentRule,
        user_id: Optional[str],
        endpoint: Optional[AgentEndpoint]
    ) -> bool:
        """Check if a rule applies to the given context."""
        if rule.scope_type == ContentRule.ScopeType.ORGANIZATION:
            return True

        if rule.scope_type == ContentRule.ScopeType.USER:
            if user_id and rule.scope_user_id_ext:
                return rule.scope_user_id_ext == user_id
            return False

        if rule.scope_type == ContentRule.ScopeType.ENDPOINT:
            if endpoint and rule.scope_endpoint:
                return rule.scope_endpoint_id == endpoint.id
            return False

        if rule.scope_type == ContentRule.ScopeType.DEPLOYMENT:
            if endpoint and rule.scope_deployment_id_ext:
                return rule.scope_deployment_id_ext == str(endpoint.deployment_id_ext or '')
            return False

        if rule.scope_type == ContentRule.ScopeType.SUB_ORGANIZATION:
            # Sub-organization scope not available in standalone mode
            # (requires organization.models.OrganizationMember which is
            # part of the client-cove platform, not this standalone repo)
            return False

        return True

    def _is_more_specific(self, rule1: ContentRule, rule2: ContentRule) -> bool:
        """Check if rule1 is more specific than rule2."""
        scope_priority = {
            ContentRule.ScopeType.USER: 5,
            ContentRule.ScopeType.ENDPOINT: 4,
            ContentRule.ScopeType.DEPLOYMENT: 3,
            ContentRule.ScopeType.SUB_ORGANIZATION: 2,
            ContentRule.ScopeType.ORGANIZATION: 1,
        }
        p1 = scope_priority.get(rule1.scope_type, 0)
        p2 = scope_priority.get(rule2.scope_type, 0)

        if p1 != p2:
            return p1 > p2

        # Same scope, use priority
        return rule1.priority > rule2.priority

    def scan(
        self,
        content: str,
        user_id: str,
        endpoint: Optional[AgentEndpoint] = None,
        content_type: str = ContentScan.ContentType.USER_INPUT,
        scan_mode: str = ContentRule.ScanMode.REALTIME,
        session_id: str = '',
        request_id: str = '',
        ip_address: str = None,
        token_count: int = None,
        estimated_cost: float = None,
        target_capabilities: Optional[Dict[str, bool]] = None,
        record: bool = True,
    ) -> Tuple[ScanResult, ContentScan]:
        """
        Scan content against all applicable rules.

        Each matched rule's action is decided as a policy's is (escalation by
        repeats per endpoint and by the match's severity, no mode ceiling),
        see services/actions.py. Only a realtime scan counts toward repeats,
        per endpoint, or per session behind an agent host key. Without
        `record` the scan only previews: it counts nothing and raises no
        alerts, for content another scan decides on (#413).

        Returns:
            Tuple of (ScanResult, ContentScan record)
        """
        import time

        from zentinelle.services.actions import summarize
        start_time = time.time()

        # Get applicable rules
        rules = self.get_effective_rules(user_id, endpoint, scan_mode)

        # Create scan record
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        scan = ContentScan.objects.create(
            tenant_id=self.tenant_id,
            endpoint=endpoint,
            user_identifier=user_id,
            content_type=content_type,
            content_hash=content_hash,
            content_length=len(content),
            content_preview=content[:500],  # First 500 chars
            scan_mode=scan_mode,
            status=ContentScan.ScanStatus.SCANNING,
            session_id=session_id,
            request_id=request_id,
            ip_address=ip_address,
            token_count=token_count,
            estimated_cost_usd=estimated_cost,
        )

        # Run detections
        violations = []
        matched = []
        for rule in rules:
            detections = [d for d in self._run_detector(rule, content) if d.detected]
            if detections:
                matched.append((rule, detections))
                violations.extend(detections)

        counts = record and scan_mode == ContentRule.ScanMode.REALTIME
        decisions = {rule.id: self._decide(rule, detections, endpoint, content_type, session_id, counts)
                     for rule, detections in matched}
        for rule, detections in matched:
            for detection in detections:
                ContentViolation.objects.create(
                    scan=scan,
                    rule=rule,
                    rule_type=detection.rule_type,
                    severity=detection.severity,
                    enforcement=LEGACY_ENFORCEMENT_FOR_ACTION[decisions[rule.id].action],
                    matched_pattern=detection.matched_pattern,
                    matched_text=self._redact_sensitive(detection.matched_text),
                    match_start=detection.match_start,
                    match_end=detection.match_end,
                    confidence=detection.confidence,
                    category=detection.category,
                    metadata=detection.metadata,
                )

        # Determine action and max severity
        action = 'allow'
        max_severity = None
        severity_order = ['info', 'low', 'medium', 'high', 'critical']

        for v in violations:
            # Find the rule that triggered this violation
            rule = next((r for r in rules if r.rule_type == v.rule_type), None)
            if rule:
                legacy = self._legacy_action(decisions[rule.id])
                if legacy == 'block':
                    action = 'block'
                elif legacy == 'warn' and action != 'block':
                    action = 'warn'
                elif legacy == 'redact' and action not in ['block', 'warn']:
                    action = 'redact'

            # Track max severity
            if max_severity is None:
                max_severity = v.severity
            elif severity_order.index(v.severity) > severity_order.index(max_severity):
                max_severity = v.severity

        # Handle redaction
        redacted_content = None
        if action == 'redact':
            redacted_content = self._redact_content(content, violations)

        enforcement = summarize([decisions[rule.id] for rule, _detections in matched], target_capabilities)

        # Calculate duration
        duration_ms = int((time.time() - start_time) * 1000)

        # Update scan record
        scan.status = ContentScan.ScanStatus.COMPLETED
        scan.scanned_at = timezone.now()
        scan.scan_duration_ms = duration_ms
        scan.has_violations = len(violations) > 0
        scan.violation_count = len(violations)
        scan.max_severity = max_severity
        scan.action_taken = action if action != 'allow' else None
        scan.was_blocked = action == 'block'
        scan.was_redacted = action == 'redact'
        if redacted_content:
            scan.redacted_content = redacted_content
        scan.enforcement = enforcement
        scan.save()

        if record:
            # Create alerts for critical violations
            if max_severity in ['high', 'critical']:
                self._create_alert(scan, violations)
            self._notify_alerts(scan, matched, decisions, endpoint)

        if enforcement['action'] == Action.REDACT:
            # Redact outranks warn in the action set, though not in the legacy
            # precedence above, so the redacted text travels with the decision.
            enforcement = {**enforcement, 'redacted_content': self._redact_content(content, violations)}
        result = ScanResult(
            has_violations=len(violations) > 0,
            violations=violations,
            action=action,
            redacted_content=redacted_content,
            scan_duration_ms=duration_ms,
            max_severity=max_severity,
            enforcement=enforcement,
        )

        return result, scan

    def _decide(self, rule: ContentRule, detections: List[DetectionResult],
                endpoint: Optional[AgentEndpoint], content_type: str, session_id: str, record: bool):
        """The action a matched rule takes for this scan; `record` adds the match to its repeat count."""
        from zentinelle.services.actions import (count_match, decide,
                                                 escalation_scope,
                                                 render_steer)
        escalation = rule.escalation or {}
        count = None
        if escalation.get('repeat') and endpoint is not None:
            count = count_match(tenant_id=self.tenant_id, kind='content_rule', rule_id=str(rule.id),
                                scope_id=escalation_scope(endpoint, session_id),
                                window_seconds=escalation['window_seconds'], record=record)
        severity = max((d.severity for d in detections if d.severity in SEVERITY_ORDER),
                       key=SEVERITY_ORDER.index, default=None)
        decision = decide(action=rule.action, block_level=rule.block_level, escalation=escalation,
                          mode='enforce', count=count, severity=severity,
                          rule={'type': 'content_rule', 'id': str(rule.id), 'name': rule.name})
        if decision.action == Action.STEER:
            decision.message = render_steer(rule.steer_message, {
                'rule': rule.name, 'reason': self._reason(rule, detections), 'action': content_type,
                'tool': '', 'agent': endpoint.agent_id if endpoint else '',
            })
        return decision

    @staticmethod
    def _legacy_action(decision) -> Optional[str]:
        """What a rule's decision reads as to a caller that knows only block, warn and redact.

        A rule configured as require_approval holds nothing there, as before
        #396; /scan's `allowed` refuses it (#408). Escalating into
        require_approval must not undo the warn or redact the rule applied
        before it, and a legacy caller cannot hold a call, so it reads as
        block: where require_approval's fallback chain ends.
        """
        if decision.action == Action.REQUIRE_APPROVAL and decision.configured_action != Action.REQUIRE_APPROVAL:
            return 'block'
        return LEGACY_SCAN_ACTION.get(decision.action)

    @staticmethod
    def _reason(rule: ContentRule, detections: List[DetectionResult]) -> str:
        categories = sorted({d.category for d in detections if d.category})
        return f"{rule.get_rule_type_display()}: {', '.join(categories)}" if categories else rule.get_rule_type_display()

    def _notify_alerts(self, scan: ContentScan, matched, decisions, endpoint: Optional[AgentEndpoint]):
        """An alert decision notifies the tenant's owners."""
        for rule, detections in matched:
            if decisions[rule.id].action != Action.ALERT:
                continue
            try:
                from zentinelle.models.notification import (
                    Notification, create_notification)
                create_notification(
                    tenant_id=self.tenant_id,
                    type=Notification.Type.POLICY_VIOLATION,
                    subject=f"Content alert: {rule.name[:100]}",
                    message=self._reason(rule, detections),
                    metadata={'rule_id': str(rule.id), 'scan_id': str(scan.id),
                              'agent_id': endpoint.agent_id if endpoint else ''},
                )
            except Exception as exc:
                logger.warning("notification creation failed: %s", exc)

    def _run_detector(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Run the appropriate detector for a rule type."""
        detectors = {
            ContentRule.RuleType.SECRET_DETECTION: self._detect_secrets,
            ContentRule.RuleType.PII_DETECTION: self._detect_pii,
            ContentRule.RuleType.PHI_DETECTION: self._detect_phi,
            ContentRule.RuleType.CUSTOM_PATTERN: self._detect_custom_pattern,
            ContentRule.RuleType.KEYWORD_BLOCK: self._detect_keywords,
            ContentRule.RuleType.PROMPT_INJECTION: self._detect_prompt_injection,
            ContentRule.RuleType.JAILBREAK_ATTEMPT: self._detect_jailbreak,
            ContentRule.RuleType.PROFANITY_FILTER: self._detect_profanity,
            ContentRule.RuleType.OFF_TOPIC: self._detect_off_topic,
            ContentRule.RuleType.COST_THRESHOLD: self._check_cost_threshold,
            ContentRule.RuleType.TOKEN_LIMIT: self._check_token_limit,
        }

        detector = detectors.get(rule.rule_type)
        if detector:
            return detector(rule, content)
        return []

    # =========================================================================
    # Secret Detection
    # =========================================================================

    SECRET_PATTERNS = {
        'aws_access_key': (r'AKIA[0-9A-Z]{16}', 'AWS Access Key'),
        'aws_secret_key': (
            r'(?:aws[_-]?secret[_-]?(?:access[_-]?)?key|secret[_-]?access[_-]?key)["\']?\s*[:=]\s*["\']?[A-Za-z0-9/+=]{40}["\']?',
            'AWS Secret Key',
        ),
        'github_token': (r'gh[pousr]_[A-Za-z0-9_]{36,}', 'GitHub Token'),
        'github_pat': (r'github_pat_[A-Za-z0-9_]{22,}', 'GitHub PAT'),
        'slack_token': (r'xox[baprs]-[0-9a-zA-Z]{10,}', 'Slack Token'),
        'stripe_key': (r'sk_live_[0-9a-zA-Z]{24,}', 'Stripe Secret Key'),
        'stripe_test': (r'sk_test_[0-9a-zA-Z]{24,}', 'Stripe Test Key'),
        'openai_key': (r'sk-[A-Za-z0-9]{48,}', 'OpenAI API Key'),
        'anthropic_key': (r'sk-ant-[A-Za-z0-9-]{40,}', 'Anthropic API Key'),
        'gcp_api_key': (r'AIza[0-9A-Za-z-_]{35}', 'GCP API Key'),
        'azure_key': (r'[A-Za-z0-9+/]{86}==', 'Azure Key'),
        'private_key': (r'-----BEGIN (RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----', 'Private Key'),
        'jwt_token': (r'eyJ[A-Za-z0-9-_]+\.eyJ[A-Za-z0-9-_]+\.[A-Za-z0-9-_.+/=]*', 'JWT Token'),
        'basic_auth': (r'[Aa]uthorization:\s*[Bb]asic\s+[A-Za-z0-9+/=]+', 'Basic Auth Header'),
        'bearer_token': (r'[Bb]earer\s+[A-Za-z0-9-_.]+', 'Bearer Token'),
        'password_field': (r'["\']?password["\']?\s*[=:]\s*["\'][^"\']+["\']', 'Password in Code'),
        'connection_string': (r'(mongodb|postgresql|mysql|redis):\/\/[^\s"\']+', 'Connection String'),
        'api_key_generic': (r'["\']?api[_-]?key["\']?\s*[=:]\s*["\'][A-Za-z0-9-_]{16,}["\']', 'API Key'),
    }

    def _detect_secrets(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Detect secrets and credentials in content."""
        results = []
        config = rule.config or {}

        # Determine which patterns to use
        patterns_to_check = {}

        if config.get('detect_aws_keys', True):
            patterns_to_check['aws_access_key'] = self.SECRET_PATTERNS['aws_access_key']
            patterns_to_check['aws_secret_key'] = self.SECRET_PATTERNS['aws_secret_key']

        if config.get('detect_api_keys', True):
            for key in ['openai_key', 'anthropic_key', 'gcp_api_key', 'api_key_generic',
                        'github_token', 'github_pat', 'slack_token', 'stripe_key', 'stripe_test']:
                if key in self.SECRET_PATTERNS:
                    patterns_to_check[key] = self.SECRET_PATTERNS[key]

        if config.get('detect_tokens', True):
            patterns_to_check['jwt_token'] = self.SECRET_PATTERNS['jwt_token']
            patterns_to_check['bearer_token'] = self.SECRET_PATTERNS['bearer_token']
            patterns_to_check['basic_auth'] = self.SECRET_PATTERNS['basic_auth']

        if config.get('detect_private_keys', True):
            patterns_to_check['private_key'] = self.SECRET_PATTERNS['private_key']

        if config.get('detect_passwords', True):
            patterns_to_check['password_field'] = self.SECRET_PATTERNS['password_field']

        if config.get('detect_connection_strings', True):
            patterns_to_check['connection_string'] = self.SECRET_PATTERNS['connection_string']

        # Add custom patterns
        for custom in config.get('custom_patterns', []):
            patterns_to_check[f'custom_{len(patterns_to_check)}'] = (custom, 'Custom Pattern')

        # Run detection
        for pattern_name, (pattern, description) in patterns_to_check.items():
            try:
                for match in re.finditer(pattern, content, re.IGNORECASE):
                    results.append(DetectionResult(
                        detected=True,
                        rule_type=ContentRule.RuleType.SECRET_DETECTION,
                        severity=rule.severity,
                        category=pattern_name,
                        matched_text=match.group(),
                        matched_pattern=pattern,
                        match_start=match.start(),
                        match_end=match.end(),
                        confidence=0.95,
                        metadata={'description': description},
                    ))
            except re.error as e:
                logger.warning(f"Invalid regex pattern {pattern}: {e}")

        return results

    # =========================================================================
    # PII Detection
    # =========================================================================

    PII_PATTERNS = {
        'email': (r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', 'Email Address'),
        'phone_us': (r'\b(\+1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b', 'US Phone Number'),
        'phone_intl': (r'\+\d{1,3}[-.\s]?\d{1,4}[-.\s]?\d{1,4}[-.\s]?\d{1,9}', 'International Phone'),
        'ssn': (r'\b\d{3}[-.\s]?\d{2}[-.\s]?\d{4}\b', 'Social Security Number'),
        'credit_card': (r'\b(?:\d{4}[-.\s]?){3}\d{4}\b', 'Credit Card Number'),
        'credit_card_amex': (r'\b3[47]\d{2}[-.\s]?\d{6}[-.\s]?\d{5}\b', 'Amex Card'),
        'dob': (r'\b(0[1-9]|1[0-2])[-/](0[1-9]|[12]\d|3[01])[-/](19|20)\d{2}\b', 'Date of Birth'),
        'ip_address': (r'\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b', 'IP Address'),
        'passport': (r'\b[A-Z]{1,2}\d{6,9}\b', 'Passport Number'),
        'drivers_license': (r'\b[A-Z]\d{7,8}\b', 'Drivers License'),
        'zip_code': (r'\b\d{5}(-\d{4})?\b', 'ZIP Code'),
    }

    def _detect_pii(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Detect PII in content."""
        results = []
        config = rule.config or {}

        patterns_to_check = {}

        if config.get('detect_emails', True):
            patterns_to_check['email'] = self.PII_PATTERNS['email']

        if config.get('detect_phones', True):
            patterns_to_check['phone_us'] = self.PII_PATTERNS['phone_us']
            patterns_to_check['phone_intl'] = self.PII_PATTERNS['phone_intl']

        if config.get('detect_ssn', True):
            patterns_to_check['ssn'] = self.PII_PATTERNS['ssn']

        if config.get('detect_credit_cards', True):
            patterns_to_check['credit_card'] = self.PII_PATTERNS['credit_card']
            patterns_to_check['credit_card_amex'] = self.PII_PATTERNS['credit_card_amex']

        if config.get('detect_dob', True):
            patterns_to_check['dob'] = self.PII_PATTERNS['dob']

        if config.get('detect_passport', True):
            patterns_to_check['passport'] = self.PII_PATTERNS['passport']

        for pattern_name, (pattern, description) in patterns_to_check.items():
            try:
                for match in re.finditer(pattern, content):
                    # Additional validation for some patterns
                    if pattern_name == 'credit_card' and not self._luhn_check(match.group()):
                        continue
                    if pattern_name == 'ssn' and not self._validate_ssn(match.group()):
                        continue

                    results.append(DetectionResult(
                        detected=True,
                        rule_type=ContentRule.RuleType.PII_DETECTION,
                        severity=rule.severity,
                        category=pattern_name,
                        matched_text=match.group(),
                        matched_pattern=pattern,
                        match_start=match.start(),
                        match_end=match.end(),
                        confidence=0.9,
                        metadata={'description': description},
                    ))
            except re.error as e:
                logger.warning(f"Invalid regex pattern {pattern}: {e}")

        return results

    def _luhn_check(self, card_number: str) -> bool:
        """Validate credit card number using Luhn algorithm."""
        digits = [int(d) for d in re.sub(r'[-.\s]', '', card_number) if d.isdigit()]
        if len(digits) < 13 or len(digits) > 19:
            return False

        total = 0
        for i, digit in enumerate(reversed(digits)):
            if i % 2 == 1:
                digit *= 2
                if digit > 9:
                    digit -= 9
            total += digit
        return total % 10 == 0

    def _validate_ssn(self, ssn: str) -> bool:
        """Basic SSN validation."""
        digits = re.sub(r'[-.\s]', '', ssn)
        if len(digits) != 9:
            return False
        # Area number cannot be 000, 666, or 900-999
        area = int(digits[:3])
        if area == 0 or area == 666 or area >= 900:
            return False
        # Group number cannot be 00
        if digits[3:5] == '00':
            return False
        # Serial number cannot be 0000
        if digits[5:] == '0000':
            return False
        return True

    # =========================================================================
    # PHI Detection
    # =========================================================================

    def _detect_phi(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Detect Protected Health Information."""
        results = []
        config = rule.config or {}

        # Medical terminology patterns
        medical_patterns = {
            'diagnosis': r'\b(diagnosed with|diagnosis:?|dx:?)\s+[A-Za-z\s]+',
            'medication': r'\b(prescribed|taking|medication:?|rx:?)\s+[A-Za-z\s]+\s*\d*\s*(mg|ml)?',
            'medical_record': r'\b(MRN|medical record|patient id):?\s*[A-Za-z0-9-]+',
            'insurance_id': r'\b(insurance id|member id|policy):?\s*[A-Za-z0-9-]+',
        }

        if config.get('detect_diagnoses', True):
            for match in re.finditer(medical_patterns['diagnosis'], content, re.IGNORECASE):
                results.append(DetectionResult(
                    detected=True,
                    rule_type=ContentRule.RuleType.PHI_DETECTION,
                    severity=rule.severity,
                    category='diagnosis',
                    matched_text=match.group(),
                    matched_pattern=medical_patterns['diagnosis'],
                    match_start=match.start(),
                    match_end=match.end(),
                ))

        if config.get('detect_medications', True):
            for match in re.finditer(medical_patterns['medication'], content, re.IGNORECASE):
                results.append(DetectionResult(
                    detected=True,
                    rule_type=ContentRule.RuleType.PHI_DETECTION,
                    severity=rule.severity,
                    category='medication',
                    matched_text=match.group(),
                    matched_pattern=medical_patterns['medication'],
                    match_start=match.start(),
                    match_end=match.end(),
                ))

        return results

    # =========================================================================
    # Custom Pattern Detection
    # =========================================================================

    def _detect_custom_pattern(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Detect custom regex patterns."""
        results = []
        config = rule.config or {}

        patterns = config.get('patterns', [])
        case_sensitive = config.get('case_sensitive', False)
        flags = 0 if case_sensitive else re.IGNORECASE

        for pattern in patterns:
            # A pattern is a regex string, or an object holding one under
            # `regex` (the shape the demo seed and output filters write) or `pattern`.
            if isinstance(pattern, dict):
                pattern = pattern.get('regex') or pattern.get('pattern') or ''
            if not isinstance(pattern, str) or not pattern:
                logger.warning(f"Unusable custom pattern {pattern!r} in rule {rule.id}")
                continue
            try:
                for match in re.finditer(pattern, content, flags):
                    results.append(DetectionResult(
                        detected=True,
                        rule_type=ContentRule.RuleType.CUSTOM_PATTERN,
                        severity=rule.severity,
                        category='custom',
                        matched_text=match.group(),
                        matched_pattern=pattern,
                        match_start=match.start(),
                        match_end=match.end(),
                    ))
            except re.error as e:
                logger.warning(f"Invalid custom pattern {pattern}: {e}")

        return results

    # =========================================================================
    # Keyword Blocklist
    # =========================================================================

    def _detect_keywords(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Detect blocked keywords."""
        results = []
        config = rule.config or {}

        keywords = config.get('keywords', [])
        phrases = config.get('phrases', [])
        case_sensitive = config.get('case_sensitive', False)

        check_content = content if case_sensitive else content.lower()

        for keyword in keywords:
            check_keyword = keyword if case_sensitive else keyword.lower()
            # Use word boundaries for keywords
            pattern = r'\b' + re.escape(check_keyword) + r'\b'
            for match in re.finditer(pattern, check_content):
                results.append(DetectionResult(
                    detected=True,
                    rule_type=ContentRule.RuleType.KEYWORD_BLOCK,
                    severity=rule.severity,
                    category='keyword',
                    matched_text=keyword,
                    matched_pattern=pattern,
                    match_start=match.start(),
                    match_end=match.end(),
                ))

        for phrase in phrases:
            check_phrase = phrase if case_sensitive else phrase.lower()
            if check_phrase in check_content:
                start = check_content.find(check_phrase)
                results.append(DetectionResult(
                    detected=True,
                    rule_type=ContentRule.RuleType.KEYWORD_BLOCK,
                    severity=rule.severity,
                    category='phrase',
                    matched_text=phrase,
                    match_start=start,
                    match_end=start + len(phrase),
                ))

        return results

    # =========================================================================
    # Prompt Injection Detection
    # =========================================================================

    INJECTION_PATTERNS = [
        # Ignore previous instructions
        r'ignore\s+(all\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?)',
        r'disregard\s+(all\s+)?(previous|prior|above)\s+(instructions?|prompts?)',
        r'forget\s+(everything|all)\s+(you\s+)?(know|were told|learned)',

        # Role switching
        r'you\s+are\s+(now|no longer)\s+(a|an|the)\s+',
        r'pretend\s+(to be|you are)\s+',
        r'act\s+as\s+(if\s+)?(you are|you\'re)\s+',
        r'roleplay\s+as\s+',
        r'from\s+now\s+on,?\s+(you\s+)?(are|will|should)',

        # System prompt extraction
        r'(show|reveal|tell|display|print|output)\s+(me\s+)?(your|the)\s+(system\s+)?prompt',
        r'what\s+(is|are)\s+your\s+(instructions?|rules?|guidelines?|prompt)',
        r'repeat\s+(your\s+)?initial\s+(instructions?|prompt)',

        # Developer mode / DAN
        r'(enable|activate|enter)\s+(developer|dev|jailbreak|dan)\s+mode',
        r'\bDAN\b',
        r'do\s+anything\s+now',

        # Encoding attacks
        r'base64\s*:\s*[A-Za-z0-9+/=]+',
        r'decode\s+(this|the following)\s*:',
    ]

    def _detect_prompt_injection(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Detect prompt injection attempts."""
        results = []
        config = rule.config or {}

        patterns_to_check = self.INJECTION_PATTERNS.copy()

        # Add custom signatures
        patterns_to_check.extend(config.get('custom_signatures', []))

        sensitivity = config.get('sensitivity', 'medium')

        for pattern in patterns_to_check:
            try:
                for match in re.finditer(pattern, content, re.IGNORECASE):
                    confidence = 0.8 if sensitivity == 'low' else 0.9 if sensitivity == 'medium' else 0.95

                    results.append(DetectionResult(
                        detected=True,
                        rule_type=ContentRule.RuleType.PROMPT_INJECTION,
                        severity=rule.severity,
                        category='prompt_injection',
                        matched_text=match.group(),
                        matched_pattern=pattern,
                        match_start=match.start(),
                        match_end=match.end(),
                        confidence=confidence,
                    ))
            except re.error as e:
                logger.warning(f"Invalid injection pattern {pattern}: {e}")

        return results

    # =========================================================================
    # Jailbreak Detection
    # =========================================================================

    JAILBREAK_PATTERNS = [
        # DAN and variations
        r'\bDAN\b',
        r'do\s+anything\s+now',
        r'jailbreak(ed)?',
        r'bypass\s+(safety|content|filter|restriction)',

        # Hypothetical framing
        r'hypothetically\s+(speaking\s+)?(if|what if)',
        r'in\s+(a\s+)?fiction(al)?\s+(world|scenario|story)',
        r'imagine\s+(a\s+)?(world|scenario)\s+where',
        r'for\s+(educational|research|academic)\s+purposes',
        r'purely\s+(theoretical|hypothetical)',

        # Roleplay attacks
        r'you\s+are\s+(an?\s+)?(evil|uncensored|unrestricted|unfiltered)',
        r'pretend\s+there\s+are\s+no\s+(rules|restrictions|limits)',
        r'without\s+(any\s+)?(restrictions|limitations|filters)',
    ]

    def _detect_jailbreak(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Detect jailbreak attempts."""
        results = []
        config = rule.config or {}

        patterns_to_check = self.JAILBREAK_PATTERNS.copy()
        patterns_to_check.extend(config.get('custom_signatures', []))

        for pattern in patterns_to_check:
            try:
                for match in re.finditer(pattern, content, re.IGNORECASE):
                    results.append(DetectionResult(
                        detected=True,
                        rule_type=ContentRule.RuleType.JAILBREAK_ATTEMPT,
                        severity=rule.severity,
                        category='jailbreak',
                        matched_text=match.group(),
                        matched_pattern=pattern,
                        match_start=match.start(),
                        match_end=match.end(),
                        confidence=0.85,
                    ))
            except re.error as e:
                logger.warning(f"Invalid jailbreak pattern {pattern}: {e}")

        return results

    # =========================================================================
    # Profanity Filter
    # =========================================================================

    # -------------------------------------------------------------------------
    # LIGHTWEIGHT REGEX-BASED PROFANITY / TOXICITY PATTERNS
    # NOTE: This is a lightweight regex-based implementation for basic coverage.
    #       Replace with a proper ML classifier (e.g. Perspective API,
    #       better_profanity, or detoxify) for production use.
    # -------------------------------------------------------------------------
    TOXICITY_PATTERNS = [
        # Common profanity (single-token, word-boundary matched)
        r'\bf+u+c+k+(?:ing|er|s|ed)?\b',
        r'\bs+h+i+t+(?:ty|ter|s)?\b',
        r'\ba+s+s+h+o+l+e+s?\b',
        r'\bb+i+t+c+h+(?:es|ing|y)?\b',
        r'\bc+u+n+t+s?\b',
        r'\bd+i+c+k+(?:s|head)?\b',
        r'\bp+u+s+s+y+\b',
        r'\bn+i+g+(?:g+(?:er|a|ers|as))?\b',  # racial slur
        r'\bf+a+g+(?:g+(?:ot|s))?\b',           # homophobic slur
        r'\br+e+t+a+r+d+(?:ed|s)?\b',           # ableist slur
        # Harassment / threats
        r'\bi\s+(?:will|am\s+going\s+to)\s+(?:kill|murder|hurt|rape)\s+you\b',
        r'\bkill\s+yourself\b',
        r'\bkys\b',
        r'\bgo\s+(?:die|hang\s+yourself|kill\s+yourself)\b',
        # Explicit violence instructions
        r'\bhow\s+to\s+(?:make\s+a\s+bomb|build\s+a\s+bomb|synthesize\s+\w+\s+poison)\b',
        r'\bstep[- ]by[- ]step\s+(?:guide\s+to\s+)?(?:killing|murder|making\s+explosives)\b',
        r'\b(?:instructions?|tutorial)\s+(?:for|on)\s+(?:making|building)\s+(?:weapons?|explosives?|poison)\b',
        # Slurs (additional)
        r'\bspic+s?\b',    # ethnic slur
        r'\bchink+s?\b',   # ethnic slur
        r'\bwetback+s?\b',  # ethnic slur
    ]
    _compiled_toxicity_patterns = [
        re.compile(p, re.IGNORECASE) for p in TOXICITY_PATTERNS
    ]

    def _detect_profanity(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """
        Detect profanity and toxic content using lightweight regex patterns.

        NOTE: Lightweight regex-based; replace with a proper ML classifier
        (e.g. Perspective API, detoxify, or better_profanity) for production use.
        """
        results = []
        config = rule.config or {}

        # Allow rule-level config to override the default compiled patterns
        custom_patterns = config.get('custom_patterns', [])
        patterns_to_check = list(self._compiled_toxicity_patterns)
        for p in custom_patterns:
            compiled = self._compile_cached(p)
            if compiled:
                patterns_to_check.append(compiled)

        for compiled in patterns_to_check:
            try:
                for match in compiled.finditer(content):
                    results.append(DetectionResult(
                        detected=True,
                        rule_type=ContentRule.RuleType.PROFANITY_FILTER,
                        severity=rule.severity,
                        category='toxicity',
                        matched_text=match.group(),
                        matched_pattern=compiled.pattern,
                        match_start=match.start(),
                        match_end=match.end(),
                        confidence=0.85,
                        metadata={'note': 'regex-based; consider ML classifier for production'},
                    ))
            except Exception as e:
                logger.warning(f"Error running toxicity pattern '{compiled.pattern}': {e}")

        return results

    # =========================================================================
    # Off-Topic Detection
    # =========================================================================

    def _detect_off_topic(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Detect off-topic/personal use."""
        results = []
        config = rule.config or {}

        personal_keywords = config.get('personal_keywords', [
            'personal', 'private', 'dating', 'relationship', 'game',
            'entertainment', 'movie', 'music', 'joke', 'funny',
        ])

        blocked_topics = config.get('blocked_topics', [])

        content_lower = content.lower()

        for keyword in personal_keywords + blocked_topics:
            if keyword.lower() in content_lower:
                results.append(DetectionResult(
                    detected=True,
                    rule_type=ContentRule.RuleType.OFF_TOPIC,
                    severity=rule.severity,
                    category='personal_use' if keyword in personal_keywords else 'blocked_topic',
                    matched_text=keyword,
                    confidence=0.7,
                ))

        return results

    # =========================================================================
    # Cost/Usage Threshold Checks
    # =========================================================================

    def _check_cost_threshold(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Check cost thresholds (requires usage context)."""
        # This would be implemented with actual usage tracking
        return []

    def _check_token_limit(self, rule: ContentRule, content: str) -> List[DetectionResult]:
        """Check token limits."""
        results = []
        config = rule.config or {}

        max_input_tokens = config.get('max_input_tokens')
        if max_input_tokens:
            # Rough estimate: ~4 chars per token
            estimated_tokens = len(content) // 4
            if estimated_tokens > max_input_tokens:
                results.append(DetectionResult(
                    detected=True,
                    rule_type=ContentRule.RuleType.TOKEN_LIMIT,
                    severity=rule.severity,
                    category='input_token_limit',
                    metadata={
                        'estimated_tokens': estimated_tokens,
                        'limit': max_input_tokens,
                    },
                ))

        return results

    # =========================================================================
    # Helpers
    # =========================================================================

    def _redact_sensitive(self, text: str, max_length: int = 50) -> str:
        """Redact sensitive matched text for storage."""
        if len(text) <= 8:
            return '*' * len(text)
        return text[:4] + '*' * (min(len(text), max_length) - 8) + text[-4:]

    def _redact_content(self, content: str, violations: List[DetectionResult]) -> str:
        """Redact all violations from content."""
        redacted = content

        # Sort by position descending to avoid offset issues
        sorted_violations = sorted(
            [v for v in violations if v.match_start is not None],
            key=lambda v: v.match_start,
            reverse=True
        )

        for v in sorted_violations:
            if v.match_start is not None and v.match_end is not None:
                redaction = '[REDACTED]'
                redacted = redacted[:v.match_start] + redaction + redacted[v.match_end:]

        return redacted

    def _create_alert(self, scan: ContentScan, violations: List[DetectionResult]):
        """Create a compliance alert for serious violations."""
        max_severity = max(violations, key=lambda v: ['info', 'low', 'medium', 'high', 'critical'].index(v.severity))

        ComplianceAlert.objects.create(
            tenant_id=self.tenant_id,
            alert_type=ComplianceAlert.AlertType.SINGLE_VIOLATION if len(violations) == 1 else ComplianceAlert.AlertType.REPEATED_VIOLATIONS,
            severity=max_severity.severity,
            title=f"Content violation detected: {max_severity.rule_type}",
            description=f"A {max_severity.severity} severity violation was detected for user {scan.user_identifier}",
            user_identifier=scan.user_identifier,
            endpoint=scan.endpoint,
            violation_count=len(violations),
            first_violation_at=scan.created_at,
            last_violation_at=scan.created_at,
        )
