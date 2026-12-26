{{/*
The apps of the catalog (kubernetes/apps/catalog/<name>.yaml, docs/adr/033), as a JSON list of names. Besides the names,
the chart only reads the repo of each app (apps.external): ArgoCD (the ApplicationSets) reads the rest.
*/}}
{{- define "apps.catalogNames" -}}
{{- $names := list -}}
{{- range $path, $_ := .Files.Glob "catalog/*.yaml" -}}
{{- $names = append $names (trimSuffix ".yaml" (base $path)) -}}
{{- end -}}
{{- toJson (sortAlpha $names) -}}
{{- end -}}

{{/*
Every app from another repo, as JSON {name: {repoURL, namespace}}: `apps`, the catalog and, in CI, the smoke app.
*/}}
{{- define "apps.external" -}}
{{- $apps := dict -}}
{{- range $name, $app := .Values.apps -}}
{{- $_ := set $apps $name (dict "repoURL" $app.repoURL "namespace" ($app.namespace | default $name)) -}}
{{- end -}}
{{- range $path, $_ := .Files.Glob "catalog/*.yaml" -}}
{{- $name := trimSuffix ".yaml" (base $path) -}}
{{- $_ := set $apps $name (dict "repoURL" ($.Files.Get $path | fromYaml).repoURL "namespace" $name) -}}
{{- end -}}
{{- if .Values.smokeApp.enabled -}}
{{- $_ := set $apps "app-template" (dict "repoURL" .Values.smokeApp.repoURL "namespace" "app-template") -}}
{{- end -}}
{{- toJson $apps -}}
{{- end -}}

{{/*
Fails the render when a catalog name would give an Application the name of another one: an app still in `apps:`
(docs/adr/007) or the `<name>-platform` / `<name>-sso` of another app. Also when any app takes the name or the
namespace of the platform (reserved-names.yaml): its AppProject would open that namespace to the app's repo.
*/}}
{{- define "apps.checkCatalog" -}}
{{- $reserved := .Files.Get "reserved-names.yaml" | fromYamlArray -}}
{{- range $name, $app := (include "apps.external" . | fromJson) -}}
{{- range $taken := list $name $app.namespace -}}
{{- if has $taken $reserved -}}
{{- fail (printf "app %q: the name %q belongs to the platform (kubernetes/apps/reserved-names.yaml)" $name $taken) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $name := (include "apps.catalogNames" . | fromJsonArray) -}}
{{- if hasKey $.Values.apps $name -}}
{{- fail (printf "catalog/%s.yaml: %q is also under `apps` in values.yaml; an app is in one place" $name $name) -}}
{{- end -}}
{{- if and $.Values.smokeApp.enabled (eq $name "app-template") -}}
{{- fail "catalog/app-template.yaml: the name belongs to the smoke app of the CI (smokeApp in values.yaml)" -}}
{{- end -}}
{{- if or (hasSuffix "-sso" $name) (hasSuffix "-platform" $name) -}}
{{- fail (printf "catalog/%s.yaml: names ending in -sso or -platform belong to the Applications the platform creates" $name) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
The generator that stands in for a catalog file in CI (smokeApp.enabled): the same keys as a file, and the path the
templates read the name from. Nothing when the smoke app is off.
*/}}
{{- define "apps.smokeGenerator" -}}
{{- if .Values.smokeApp.enabled -}}
- list:
    elements:
      - path:
          filename: app-template.yaml
        repoURL: {{ .Values.smokeApp.repoURL }}
        targetRevision: {{ .Values.smokeApp.targetRevision }}
        imageDigest: {{ .Values.smokeApp.imageDigest }}
        database: {}
        # The template has no sign-in secrets to make (they come from scripts/app-secrets.sh, on the Pi).
        sso: false
        ssoReason: the smoke app of the CI has no one to sign in
{{- end }}
{{- end -}}
