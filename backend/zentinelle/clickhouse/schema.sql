-- ClickHouse schema for Zentinelle audit event analytics.
--
-- Tables use MergeTree engine with monthly partitioning for efficient
-- time-range queries. The shared hold-aware retention job controls expiry.
--
-- Usage:
--   Run this SQL against your ClickHouse instance to initialize the schema.
--   clickhouse-client --host <host> --query "$(cat schema.sql)"

-- =============================================================================
-- Audit Events Table
-- Stores both AuditLog (admin actions) and Event (agent activity) records.
-- =============================================================================
CREATE TABLE IF NOT EXISTS audit_events (
    event_id         UUID,
    event_type       LowCardinality(String),
    event_category   LowCardinality(String),  -- 'audit_log' or 'agent_event'
    organization_id  String,
    user_id          Nullable(String),
    agent_id         Nullable(String),         -- AgentEndpoint.agent_id (slug)
    action           LowCardinality(String),
    resource_type    LowCardinality(String),
    resource_id      String,
    resource_name    String         DEFAULT '',
    metadata         String         DEFAULT '{}',  -- JSON string
    ip_address       Nullable(IPv6),
    user_agent       String         DEFAULT '',
    correlation_id   String         DEFAULT '',
    occurred_at      DateTime64(3, 'UTC'),
    created_at       DateTime64(3, 'UTC')      DEFAULT now64(3)
)
ENGINE = MergeTree()
PARTITION BY toYYYYMM(occurred_at)
ORDER BY (organization_id, event_type, occurred_at)
SETTINGS index_granularity = 8192;


-- =============================================================================
-- Materialized View: Event counts by type per hour
-- Pre-aggregated for fast timeline queries.
-- =============================================================================
CREATE TABLE IF NOT EXISTS audit_events_hourly_counts (
    hour             DateTime,
    organization_id  String,
    event_type       LowCardinality(String),
    event_category   LowCardinality(String),
    event_count      UInt64
)
ENGINE = SummingMergeTree()
PARTITION BY toYYYYMM(hour)
ORDER BY (organization_id, event_type, event_category, hour);

CREATE MATERIALIZED VIEW IF NOT EXISTS audit_events_hourly_counts_mv
TO audit_events_hourly_counts
AS
SELECT
    toStartOfHour(occurred_at)  AS hour,
    organization_id,
    event_type,
    event_category,
    count()                     AS event_count
FROM audit_events
GROUP BY hour, organization_id, event_type, event_category;


-- =============================================================================
-- Materialized View: Event counts by agent per day
-- For "top agents by event count" queries.
-- =============================================================================
CREATE TABLE IF NOT EXISTS audit_events_agent_daily (
    day              Date,
    organization_id  String,
    agent_id         String,
    event_type       LowCardinality(String),
    event_count      UInt64
)
ENGINE = SummingMergeTree()
PARTITION BY toYYYYMM(day)
ORDER BY (organization_id, agent_id, event_type, day);

CREATE MATERIALIZED VIEW IF NOT EXISTS audit_events_agent_daily_mv
TO audit_events_agent_daily
AS
SELECT
    toDate(occurred_at)  AS day,
    organization_id,
    agent_id,
    event_type,
    count()              AS event_count
FROM audit_events
WHERE agent_id IS NOT NULL AND agent_id != ''
GROUP BY day, organization_id, agent_id, event_type;


-- =============================================================================
-- Materialized View: Daily counts per organization
-- For compliance reporting: events per org.
-- =============================================================================
CREATE TABLE IF NOT EXISTS audit_events_org_daily (
    day              Date,
    organization_id  String,
    event_category   LowCardinality(String),
    event_count      UInt64
)
ENGINE = SummingMergeTree()
PARTITION BY toYYYYMM(day)
ORDER BY (organization_id, event_category, day);

CREATE MATERIALIZED VIEW IF NOT EXISTS audit_events_org_daily_mv
TO audit_events_org_daily
AS
SELECT
    toDate(occurred_at)  AS day,
    organization_id,
    event_category,
    count()              AS event_count
FROM audit_events
GROUP BY day, organization_id, event_category;


-- =============================================================================
-- LLM Usage Ledger Table (#572 / #584)
-- FinOps canonical usage ledger with ReplacingMergeTree deduplication by
-- (tenant_id, occurred_at, request_id).
-- =============================================================================
CREATE TABLE IF NOT EXISTS llm_usage_ledger (
    tenant_id           String,
    request_id          String,
    agent_id            String,
    provider            LowCardinality(String),
    model               LowCardinality(String),
    input_tokens        UInt64,
    output_tokens       UInt64,
    cache_read_tokens   UInt64,
    cache_write_tokens  UInt64,
    reasoning_tokens    UInt64,
    cost_usd            Decimal64(6),
    occurred_at         DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree()
PARTITION BY toYYYYMM(occurred_at)
ORDER BY (tenant_id, occurred_at, request_id)
SETTINGS index_granularity = 8192;


-- =============================================================================
-- OpenTelemetry Spans Table (#572 / #584)
-- Stores ingested OTLP spans with ReplacingMergeTree deduplication by
-- (tenant_id, trace_id, span_id).
-- =============================================================================
CREATE TABLE IF NOT EXISTS otel_spans (
    tenant_id             String,
    trace_id              String,
    span_id               String,
    parent_span_id        String,
    session_id            String,
    agent_id              String,
    span_name             String,
    duration_ms           Float64,
    status                Int32,
    telemetry_attributes  String,
    occurred_at           DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree()
PARTITION BY toYYYYMM(occurred_at)
ORDER BY (tenant_id, trace_id, span_id)
SETTINGS index_granularity = 8192;
