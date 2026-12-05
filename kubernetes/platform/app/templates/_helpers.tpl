{{- define "app.name" -}}
{{- required "values.name is required" .Values.name -}}
{{- end -}}

{{- define "app.host" -}}
{{- dig "host" (include "app.name" .) .Values.app -}}
{{- end -}}

{{/* A `database` key in the catalog file turns Postgres and its backup on. Prints "true" or nothing. */}}
{{- define "app.hasDatabase" -}}
{{- if hasKey .Values.app "database" -}}true{{- end -}}
{{- end -}}

{{/* The sign-in proxy: on unless the catalog says `sso: false`, and only with the tailnet, like tsidp (docs/adr/031). */}}
{{- define "app.ssoEnabled" -}}
{{- if and (dig "sso" true .Values.app) .Values.tailscaleEnabled -}}true{{- end -}}
{{- end -}}

{{/*
Base backup time of the app (six-field cron): a slot of 5 minutes between 02:00 and 04:59 UTC chosen by the name,
so two apps rarely share one; `database.backupSchedule` overrides it. It stays well before the NAS replica
(06:00 UTC, docs/adr/014) and apart from the older clusters (immich 02:00, home-assistant 02:20).
*/}}
{{- define "app.backupSchedule" -}}
{{- $custom := dig "database" "backupSchedule" "" .Values.app -}}
{{- if $custom -}}
{{- $custom -}}
{{- else -}}
{{- $slot := mod (int (adler32sum (include "app.name" .))) 36 -}}
{{- printf "0 %d %d * * *" (mul (mod $slot 12) 5) (add 2 (div $slot 12)) -}}
{{- end -}}
{{- end -}}
