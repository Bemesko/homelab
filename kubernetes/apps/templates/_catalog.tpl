{{/*
The apps of the catalog (kubernetes/apps/catalog/<name>.yaml, docs/adr/033), as a JSON list of names. The chart only
reads the file names: ArgoCD (the ApplicationSets) reads the contents.
*/}}
{{- define "apps.catalogNames" -}}
{{- $names := list -}}
{{- range $path, $_ := .Files.Glob "catalog/*.yaml" -}}
{{- $names = append $names (trimSuffix ".yaml" (base $path)) -}}
{{- end -}}
{{- toJson (sortAlpha $names) -}}
{{- end -}}

{{/*
Fails the render when a catalog name would give an Application the name of another one: an app still in `apps:`
(docs/adr/007) or the `<name>-platform` / `<name>-sso` of another app. A name of the platform itself (grafana,
immich...) is refused by ArgoCD, which never takes over an Application its ApplicationSet does not own, and the
namespace of the app would be on the deny list of the AppProject (templates/appproject-homelab-apps.yaml).
*/}}
{{- define "apps.checkCatalog" -}}
{{- range $name := (include "apps.catalogNames" . | fromJsonArray) -}}
{{- if hasKey $.Values.apps $name -}}
{{- fail (printf "catalog/%s.yaml: %q is also under `apps` in values.yaml; an app is in one place" $name $name) -}}
{{- end -}}
{{- if and $.Values.smokeApp.enabled (eq $name "k8s-app-smoke") -}}
{{- fail "catalog/k8s-app-smoke.yaml: the name belongs to the smoke app of the CI (smokeApp in values.yaml)" -}}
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
          filename: k8s-app-smoke.yaml
        repoURL: {{ .Values.smokeApp.repoURL }}
        targetRevision: {{ .Values.smokeApp.targetRevision }}
        imageDigest: {{ .Values.smokeApp.imageDigest }}
        database: {}
        # The template has no sign-in secrets to make (they come from scripts/app-secrets.sh, on the Pi).
        sso: false
        ssoReason: the smoke app of the CI has no one to sign in
{{- end }}
{{- end -}}
