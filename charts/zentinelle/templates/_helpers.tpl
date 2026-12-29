{{/*
Expand the name of the chart.
*/}}
{{- define "zentinelle.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "zentinelle.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "zentinelle.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "zentinelle.labels" -}}
helm.sh/chart: {{ include "zentinelle.chart" . }}
app.kubernetes.io/part-of: {{ include "zentinelle.name" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
{{- end }}

{{/*
Component selector labels
*/}}
{{- define "zentinelle.selectorLabels" -}}
app.kubernetes.io/name: {{ include "zentinelle.name" .root }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/*
Resolve the Secret name (existingSecret or chart-managed secret).
*/}}
{{- define "zentinelle.secretName" -}}
{{- if .Values.existingSecret }}
{{- .Values.existingSecret }}
{{- else }}
{{- printf "%s-secrets" (include "zentinelle.fullname" .) }}
{{- end }}
{{- end }}

{{/*
Shared backend/worker environment variables.
*/}}
{{- define "zentinelle.backendEnv" -}}
- name: DJANGO_SETTINGS_MODULE
  value: "config.settings.prod"
- name: DEBUG
  value: "false"
- name: AUTH_MODE
  value: {{ .Values.config.authMode | quote }}
- name: ALLOWED_HOSTS
  value: {{ .Values.config.allowedHosts | quote }}
- name: CONTENT_CAPTURE_MODE
  value: {{ .Values.config.contentCaptureMode | quote }}
- name: NUM_PROXIES
  value: {{ .Values.config.numProxies | quote }}
- name: ZENTINELLE_METRICS_PUBLIC
  value: {{ ternary "true" "false" .Values.config.metricsPublic | quote }}
- name: TEMPORAL_ADDRESS
  value: {{ .Values.temporal.address | quote }}
- name: SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "zentinelle.secretName" . }}
      key: SECRET_KEY
- name: ZENTINELLE_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "zentinelle.secretName" . }}
      key: ZENTINELLE_SECRET_KEY
- name: ZENTINELLE_BOOTSTRAP_SECRET
  valueFrom:
    secretKeyRef:
      name: {{ include "zentinelle.secretName" . }}
      key: ZENTINELLE_BOOTSTRAP_SECRET
- name: DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ include "zentinelle.secretName" . }}
      key: DATABASE_URL
- name: REDIS_URL
  valueFrom:
    secretKeyRef:
      name: {{ include "zentinelle.secretName" . }}
      key: REDIS_URL
- name: ZENTINELLE_METRICS_TOKEN
  valueFrom:
    secretKeyRef:
      name: {{ include "zentinelle.secretName" . }}
      key: ZENTINELLE_METRICS_TOKEN
      optional: true
{{- if .Values.clickhouse.enabled }}
- name: CLICKHOUSE_HOST
  value: {{ .Values.clickhouse.host | quote }}
- name: CLICKHOUSE_PORT
  value: {{ .Values.clickhouse.port | quote }}
- name: CLICKHOUSE_DATABASE
  value: {{ .Values.clickhouse.database | quote }}
- name: CLICKHOUSE_USER
  value: {{ .Values.clickhouse.user | quote }}
- name: CLICKHOUSE_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ include "zentinelle.secretName" . }}
      key: CLICKHOUSE_PASSWORD
      optional: true
{{- end }}
{{- end }}
