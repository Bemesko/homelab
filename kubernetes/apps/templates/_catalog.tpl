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
{{- if or (hasSuffix "-sso" $name) (hasSuffix "-platform" $name) -}}
{{- fail (printf "catalog/%s.yaml: names ending in -sso or -platform belong to the Applications the platform creates" $name) -}}
{{- end -}}
{{- end -}}
{{- end -}}
