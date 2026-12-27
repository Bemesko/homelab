#!/usr/bin/env bash
# e2e assertions about what ArgoCD deploys: databases, apps, observability, and the claude user's telemetry access.
# Sourced by e2e-assert.sh (profile apps), which defines the helpers: never run it alone.
# shellcheck disable=SC2154 # the variables come from e2e-assert.sh

echo "==> Immich Postgres (CNPG) ready with the extensions"
kubectl -n immich wait cluster.postgresql.cnpg.io/immich-database --for=condition=Ready --timeout=600s
kubectl -n immich wait database.postgresql.cnpg.io/immich-database --for=jsonpath='{.status.applied}'=true --timeout=300s

echo "==> Immich answers /api/server/ping"
kubectl -n immich rollout status deployment/immich-server --timeout=600s
ping="$(kubectl get --raw /api/v1/namespaces/immich/services/immich-server:http/proxy/api/server/ping)"
grep -q '"res":"pong"' <<<"${ping}" || {
  echo "ERROR: unexpected response from Immich: ${ping}" >&2
  exit 1
}
# The config file is the one the init container joined (docs/adr/031): the plain settings are in it (the SSO Secret
# does not exist in CI, so no `oauth` block), and the server reads it.
immich_config="$(kubectl -n immich exec deployment/immich-server -- cat /merged/immich-config.yaml)"
grep -q 'machineLearning' <<<"${immich_config}" || {
  echo "ERROR: the Immich config file does not have the plain settings:" >&2
  echo "${immich_config}" >&2
  exit 1
}
kubectl -n immich exec deployment/immich-server -- printenv IMMICH_CONFIG_FILE | grep -qx '/merged/immich-config.yaml' || {
  echo "ERROR: IMMICH_CONFIG_FILE does not point at the merged file" >&2
  exit 1
}

echo "==> Obsidian (Selkies) serves the web page, both instances (docs/adr/022)"
for ns in obsidian natsidian; do
  kubectl -n "${ns}" rollout status deployment/obsidian --timeout=600s
  page="$(kubectl get --raw "/api/v1/namespaces/${ns}/services/obsidian:http/proxy/")"
  grep -qi '<html' <<<"${page}" || {
    echo "ERROR: unexpected response from Obsidian in ${ns}:" >&2
    head -c 500 <<<"${page}" >&2
    exit 1
  }
  # The home network fallback relies on the HTTPS port of the image (docs/adr/027).
  page="$(kubectl -n "${ns}" exec deployment/obsidian -c obsidian -- curl -fsSk https://127.0.0.1:3001/)"
  grep -qi '<html' <<<"${page}" || {
    echo "ERROR: unexpected HTTPS response from Obsidian in ${ns}:" >&2
    head -c 500 <<<"${page}" >&2
    exit 1
  }
done

echo "==> KeePassXC (Selkies) serves the web page on HTTP and on the HTTPS port of the home network (docs/adr/034)"
kubectl -n keepass rollout status deployment/keepass --timeout=600s
page="$(kubectl get --raw "/api/v1/namespaces/keepass/services/keepass:http/proxy/")"
grep -qi '<html' <<<"${page}" || {
  echo "ERROR: unexpected response from KeePassXC:" >&2
  head -c 500 <<<"${page}" >&2
  exit 1
}
page="$(kubectl -n keepass exec deployment/keepass -c keepass -- curl -fsSk https://127.0.0.1:3001/)"
grep -qi '<html' <<<"${page}" || {
  echo "ERROR: unexpected HTTPS response from KeePassXC:" >&2
  head -c 500 <<<"${page}" >&2
  exit 1
}

echo "==> lan-proxy routes the vault and KeePass host names on port 443 of the node (docs/adr/027)"
kubectl -n lan-proxy rollout status deployment/lan-proxy --timeout=300s
node_ip="$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')"
for vault in borbsidian natsidian keepass; do
  host="${vault}.lan.test"
  # -k: base has no certificate resolver, so Traefik answers with its self-signed certificate.
  page="$(curl -fsSk --retry 12 --retry-delay 5 --retry-all-errors --max-time 20 \
    --connect-to "${host}:443:${node_ip}:443" "https://${host}/")"
  grep -qi '<html' <<<"${page}" || {
    echo "ERROR: unexpected response from lan-proxy for ${host}:" >&2
    head -c 500 <<<"${page}" >&2
    exit 1
  }
done

echo "==> Home Assistant Postgres (CNPG) ready"
kubectl -n home-assistant wait cluster.postgresql.cnpg.io/home-assistant-database --for=condition=Ready --timeout=600s

echo "==> Home Assistant serves /manifest.json"
kubectl -n home-assistant rollout status deployment/home-assistant --timeout=900s
# From inside the pod: the API proxy adds X-Forwarded-For, and HA answers 400 to
# untrusted proxies (trust is configured through the UI, see ADR 009).
manifest="$(kubectl -n home-assistant exec deployment/home-assistant -c home-assistant -- \
  python3 -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8123/manifest.json").read().decode())')"
grep -q "Home Assistant" <<<"${manifest}" || {
  echo "ERROR: unexpected response from Home Assistant:" >&2
  head -c 500 <<<"${manifest}" >&2
  exit 1
}

echo "==> Nextcloud Postgres (CNPG) ready"
kubectl -n nextcloud wait cluster.postgresql.cnpg.io/nextcloud-database --for=condition=Ready --timeout=600s

echo "==> Nextcloud is installed and its apps, users and background jobs are configured (docs/adr/030)"
kubectl -n nextcloud rollout status deployment/nextcloud --timeout=900s
nc_exec() { kubectl -n nextcloud exec deployment/nextcloud -c nextcloud -- "$@"; }
nc_occ() { nc_exec runuser -u www-data -- php /var/www/html/occ "$@"; }
# status.php answers 200 only once installed; from inside the pod, with the trusted host `localhost`.
status="$(nc_exec curl -fsS http://localhost/status.php)"
grep -q '"installed":true' <<<"${status}" || {
  echo "ERROR: Nextcloud is not installed:" >&2
  echo "${status}" >&2
  exit 1
}
nc_apps="$(nc_occ app:list --output=json)"
for app in files_external calendar contacts tasks deck user_oidc; do
  python3 -c 'import json, sys; sys.exit(0 if sys.argv[1] in json.load(sys.stdin)["enabled"] else 1)' "${app}" <<<"${nc_apps}" || {
    echo "ERROR: Nextcloud app ${app} is not enabled" >&2
    exit 1
  }
done
users="$(nc_occ user:list --output=json)"
# Only the installer's admin: the people are created by their first sign-in with Tailscale (docs/adr/031).
grep -q '"admin"' <<<"${users}" || {
  echo "ERROR: Nextcloud user admin is missing:" >&2
  echo "${users}" >&2
  exit 1
}
# The SSD root of the NAS is an empty local volume in CI; the hook must still create the read-only External Storage.
nc_occ files_external:list --output=json | python3 -c '
import json, sys
mounts = json.load(sys.stdin)
ok = any(
    m.get("configuration", {}).get("datadir") == "/mnt/nas-ssd"
    and str(m.get("options", {}).get("readonly")).lower() == "true"
    for m in mounts
)
sys.exit(0 if ok else 1)' || {
  echo "ERROR: the read-only External Storage /mnt/nas-ssd was not created" >&2
  nc_occ files_external:list --output=json >&2
  exit 1
}
mode="$(nc_occ config:app:get core backgroundjobs_mode)"
[[ "${mode}" == "cron" ]] || {
  echo "ERROR: Nextcloud background jobs mode is '${mode}', expected cron" >&2
  exit 1
}
# The installer revokes CONNECT from PUBLIC; the hook grants it back to the CNPG metrics exporter.
can_connect="$(kubectl -n nextcloud exec nextcloud-database-1 -c postgres -- \
  psql -tAc "select has_database_privilege('cnpg_metrics_exporter', 'app', 'CONNECT')")"
[[ "${can_connect}" == "t" ]] || {
  echo "ERROR: the metrics exporter cannot connect to the Nextcloud database" >&2
  exit 1
}
# The hook runs on every start: a second run must succeed and change nothing (same users, same mounts).
before="$(
  nc_occ user:list --output=json
  nc_occ files_external:list --output=json
)"
nc_exec /docker-entrypoint-hooks.d/before-starting/before-starting.sh
after="$(
  nc_occ user:list --output=json
  nc_occ files_external:list --output=json
)"
[[ "${before}" == "${after}" ]] || {
  echo "ERROR: the Nextcloud start hook is not idempotent" >&2
  diff <(echo "${before}") <(echo "${after}") >&2 || true
  exit 1
}

echo "==> Nextcloud registers the sign-in with Tailscale once the client is set (docs/adr/031)"
# Throwaway values: the provider is only stored here; its discovery URI is read when someone signs in, and CI has no tailnet.
nc_exec env NC_OIDC_CLIENT_ID=e2e-client NC_OIDC_CLIENT_SECRET=e2e-secret \
  NC_OIDC_DISCOVERY_URI=https://idp.e2e.test/.well-known/openid-configuration \
  /docker-entrypoint-hooks.d/before-starting/before-starting.sh
# Read whole before the search: `| grep -q` stops at the first match, and with pipefail the writer it cuts off is a failure.
providers="$(nc_occ user_oidc:provider)"
grep -q Tailscale <<<"${providers}" || {
  echo "ERROR: the start hook did not register the Tailscale provider in user_oidc:" >&2
  echo "${providers}" >&2
  exit 1
}
nc_occ user_oidc:provider:delete Tailscale --force

echo "==> lan-proxy routes the Nextcloud host name (docs/adr/027, docs/adr/030)"
nc_status="$(curl -fsSk --retry 12 --retry-delay 5 --retry-all-errors --max-time 20 \
  --connect-to "nextcloud.lan.test:443:${node_ip}:443" "https://nextcloud.lan.test/status.php")"
grep -q '"installed":true' <<<"${nc_status}" || {
  echo "ERROR: unexpected response from lan-proxy for nextcloud.lan.test:" >&2
  echo "${nc_status}" >&2
  exit 1
}

if [[ "${offsite_backup}" == "true" ]]; then
  echo "==> Backup: the restic script runs end to end (local repository in CI)"
  kubectl -n backup delete job e2e-backup --ignore-not-found
  kubectl -n backup create job e2e-backup --from=cronjob/restic-backup
  kubectl -n backup wait job/e2e-backup --for=condition=Complete --timeout=600s
  backup_log="$(kubectl -n backup logs job/e2e-backup)"
  grep -q '"message_type":"summary"' <<<"${backup_log}" || {
    echo "ERROR: restic did not log the backup summary:" >&2
    echo "${backup_log}" >&2
    exit 1
  }
else
  echo "==> Backup: skipped (offsiteBackup.enabled is false in kubernetes/apps/values.yaml)"
fi

echo "==> External app (repotpl-k8s-app) in its own AppProject answers /healthz"
project="$(kubectl -n argocd get application/app-template -o jsonpath='{.spec.project}')"
if [[ "${project}" != "app-template" ]]; then
  echo "ERROR: app-template is in project '${project}', expected app-template" >&2
  exit 1
fi
kubectl -n app-template rollout status deployment/app-template --timeout=300s
health="$(kubectl get --raw /api/v1/namespaces/app-template/services/app-template:http/proxy/healthz)"
if [[ "${health}" != "ok" ]]; then
  echo "ERROR: unexpected response from the external app: '${health}'" >&2
  exit 1
fi

# The smoke app is an app of the catalog (smokeApp in kubernetes/apps/values.yaml, docs/adr/033): the platform chart gave
# it a Postgres cluster, and the template v1 reads the Secret `<app>-postgres-app` (DATABASE_URL). So this checks both
# halves: the platform (cluster and Secret) and the app (/readyz follows the database, and the notes API answers
# through the API server's proxy). The backup is off in CI (no RustFS).
echo "==> Platform of the smoke app: Postgres cluster ready, Secret <app>-postgres-app with a uri"
kubectl -n app-template wait cluster.postgresql.cnpg.io/app-template-postgres --for=condition=Ready --timeout=600s
uri="$(kubectl -n app-template get secret app-template-postgres-app -o jsonpath='{.data.uri}' | base64 -d)"
if [[ "${uri}" != postgresql://* ]]; then
  echo "ERROR: the Secret app-template-postgres-app has no postgresql:// uri" >&2
  exit 1
fi
if [[ -n "$(kubectl -n app-template get scheduledbackup.postgresql.cnpg.io -o name)" ]]; then
  echo "ERROR: the smoke app has a ScheduledBackup although there is no RustFS in CI (backupEnabled is false)" >&2
  exit 1
fi

# The app reads the database: /readyz is 200 once the migrations and the connection are done (retried, the migrations
# run in the background at boot), and the notes API answers an empty list on a fresh database.
echo "==> Smoke app reads its database: /readyz is 200 and GET /api/notes is []"
ready_ok=false
for _ in $(seq 1 30); do
  if kubectl get --raw /api/v1/namespaces/app-template/services/app-template:http/proxy/readyz >/dev/null 2>&1; then
    ready_ok=true
    break
  fi
  sleep 5
done
if [[ "${ready_ok}" != true ]]; then
  echo "ERROR: /readyz of the smoke app did not answer 200 in time" >&2
  exit 1
fi
notes="$(kubectl get --raw /api/v1/namespaces/app-template/services/app-template:http/proxy/api/notes)"
if [[ "${notes}" != "[]" ]]; then
  echo "ERROR: GET /api/notes answered '${notes}', expected []" >&2
  exit 1
fi

echo "==> Observability: Grafana answers /api/health"
kubectl -n observability rollout status deployment/grafana --timeout=600s
grafana="$(kubectl get --raw /api/v1/namespaces/observability/services/grafana:80/proxy/api/health)"
grep -q '"database": *"ok"' <<<"${grafana}" || {
  echo "ERROR: unexpected response from Grafana: ${grafana}" >&2
  exit 1
}

# prom_has <query>: Prometheus returns at least one series (a query without special characters).
prom_has() {
  kubectl get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=$1" |
    grep -q '"result":\[{'
}
echo "==> Observability: Kubernetes metrics (ADR 013) reached Prometheus over OTLP"
retry "kube_pod_info (kube-state-metrics) no Prometheus" prom_has 'count(kube_pod_info)'
retry "container_cpu_usage_seconds_total (cAdvisor) no Prometheus" prom_has 'count(container_cpu_usage_seconds_total)'
echo "==> OpenCost: the exporter starts and computes the node cost"
kubectl -n opencost rollout status deployment/opencost --timeout=600s
retry "node_total_hourly_cost (OpenCost) no Prometheus" prom_has 'count(node_total_hourly_cost)'
# A kube_ metric from both kube-state-metrics and OpenCost doubles every sum (ADR 013). %22 is a double quote and %7E
# is "~": no series may come back.
kube_twice='count(count%20by(__name__)({__name__=%7E%22kube_.%2B%22,job=%22opencost%22})%20and%20on(__name__)count%20by(__name__)({__name__=%7E%22kube_.%2B%22,job=%22kube-state-metrics%22}))'
if prom_has "${kube_twice}"; then
  echo "ERROR: OpenCost and kube-state-metrics export the same kube_ metric" >&2
  exit 1
fi

# sum(): without it the query returns one series per stream and Loki rejects it (400) past
# 500 series, which a busy ArgoCD reaches in 10 min.
loki_has_argocd_logs() {
  kubectl get --raw '/api/v1/namespaces/observability/services/loki:3100/proxy/loki/api/v1/query?query=sum(count_over_time(%7Bk8s_namespace_name%3D%22argocd%22%7D%5B10m%5D))' |
    grep -q '"result":\[{'
}
echo "==> Observability: ArgoCD pod logs reached Loki over OTLP"
retry "logs do namespace argocd no Loki" loki_has_argocd_logs

# Prometheus sees a pause only after a scrape (1 min) and the same for its end: the checks further down run meanwhile.
claude_kubectl -n argocd annotate application hello-world "${skip}=true" homelab/pause-reason="testing the pause" >/dev/null

echo "==> Observability: synthetic trace (telemetrygen -> otel-agent -> gateway -> Tempo)"
kubectl -n observability delete job e2e-telemetrygen --ignore-not-found
kubectl -n observability create job e2e-telemetrygen \
  --image=ghcr.io/open-telemetry/opentelemetry-collector-contrib/telemetrygen:v0.167.0@sha256:8225e72d80e3f065cfd3717486cbc43edcb47787f0363a4b2f0eca9ad05d4754 \
  -- /telemetrygen traces --otlp-endpoint=otel-agent.observability.svc:4317 --otlp-insecure --traces=5 --service=e2e-telemetrygen
kubectl -n observability wait job/e2e-telemetrygen --for=condition=Complete --timeout=300s
tempo_has_trace() {
  kubectl get --raw '/api/v1/namespaces/observability/services/tempo:3200/proxy/api/search?tags=service.name%3De2e-telemetrygen' |
    grep -q '"traceID"'
}
retry "trace do e2e-telemetrygen no Tempo" tempo_has_trace

echo "==> Claude Code: queries metrics, logs and traces through the API server, and nothing else (docs/adr/040)"
telemetry=/api/v1/namespaces/observability/services
# claude_finds <path> <text>: the answer the claude user gets contains the text.
claude_finds() {
  local answer
  answer="$(claude_kubectl get --raw "${telemetry}/$1" || true)"
  if ! grep -qF "$2" <<<"${answer}"; then
    echo "ERROR: the claude user did not get '$2' from $1: ${answer:0:300}" >&2
    exit 1
  fi
}
claude_finds 'prometheus-server:80/proxy/api/v1/query?query=count(kube_pod_info)' '"result":[{'
claude_finds 'loki:3100/proxy/loki/api/v1/query_range?query=%7Bk8s_namespace_name%3D%22argocd%22%7D&since=1h&limit=1' '"result":[{'
claude_finds 'tempo:3200/proxy/api/search?tags=service.name%3De2e-telemetrygen' '"traceID"'
must_fail "the claude user reaches Grafana through the API server" claude_kubectl get --raw "${telemetry}/grafana:80/proxy/api/health"

echo "==> Claude Code: a pause reaches Prometheus, for the alert of a forgotten one (docs/adr/040)"
retry "homelab_argocd_app_paused of hello-world" prom_has 'homelab_argocd_app_paused%7Bname%3D%22hello-world%22%7D==1'
claude_kubectl -n argocd annotate application hello-world "${skip}-" homelab/pause-reason- >/dev/null

echo "==> Observability: the Grafana sidecar loaded every dashboard and alert rule"
# The expected files come from the repo itself (community + own dashboards, and the
# rules in alerts/). The sidecar writes each ConfigMap into the Grafana volume.
expected_dashboards="$(find kubernetes/workloads/observability/base/dashboards -mindepth 2 -name '*.json' -not -path '*/patches/*' | wc -l)"
expected_alert_files="$(find kubernetes/workloads/observability/base/alerts -name '*.yaml' | wc -l)"
sidecar_loaded_everything() {
  local dashboards alerts
  dashboards="$(kubectl -n observability exec deploy/grafana -c grafana-sc-dashboard -- find /tmp/dashboards -name '*.json' | wc -l)"
  alerts="$(kubectl -n observability exec deploy/grafana -c grafana-sc-alerts -- ls /etc/grafana/provisioning/alerting | grep -c 'yaml')"
  [[ "${dashboards}" -ge "${expected_dashboards}" && "${alerts}" -ge "${expected_alert_files}" ]]
}
retry "${expected_dashboards} dashboards e ${expected_alert_files} arquivos de alerta no sidecar" sidecar_loaded_everything

echo "==> Reloader restarts a Deployment when the Secret it names changes (docs/adr/032)"
# The release namespace is always watched, so a throwaway Deployment there proves the whole path: the scoped Role, the
# annotation that names the Secret, and the pod-template annotation of the `annotations` strategy.
kubectl -n reloader rollout status deploy/reloader-reloader --timeout=300s
kubectl -n reloader create secret generic e2e-reload --from-literal=value=one
kubectl -n reloader create deployment e2e-reload \
  --image=busybox:1.38.0@sha256:850f8d5ddea5167d5818f023fbbf809d9dcffc9d3c844e597e26b27b401ab7d5 -- sleep 3600
kubectl -n reloader annotate deployment/e2e-reload secret.reloader.stakater.com/reload=e2e-reload
kubectl -n reloader set env deployment/e2e-reload --from=secret/e2e-reload
kubectl -n reloader rollout status deploy/e2e-reload --timeout=300s
kubectl -n reloader create secret generic e2e-reload --from-literal=value=two --dry-run=client -o yaml | kubectl apply -f -
reloader_restarted() {
  [[ -n "$(kubectl -n reloader get deploy/e2e-reload -o jsonpath='{.spec.template.metadata.annotations.reloader\.stakater\.com/last-reloaded-from}')" ]]
}
retry "Reloader restarting the Deployment of a changed Secret" reloader_restarted
kubectl -n reloader delete deployment/e2e-reload secret/e2e-reload

echo "==> The AppProject of an app refuses the namespace of the platform (docs/adr/007)"
kubectl apply -f - <<'EOF'
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: e2e-outside
  namespace: argocd
spec:
  project: app-template
  source:
    repoURL: https://github.com/bernats-homelab/repotpl-k8s-app
    targetRevision: HEAD
    path: deploy/base
  destination:
    server: https://kubernetes.default.svc
    namespace: observability
EOF
outside_refused() {
  kubectl -n argocd get application/e2e-outside -o jsonpath='{.status.conditions[*].type}' | grep -q InvalidSpecError
}
retry "the refusal of an Application outside its namespace" outside_refused
kubectl -n argocd delete application/e2e-outside

echo "==> Claude Code: the end of the pause reaches Prometheus too (docs/adr/040)"
retry "homelab_argocd_app_paused back to 0" prom_has 'homelab_argocd_app_paused%7Bname%3D%22hello-world%22%7D==0'

# Last, because it takes the smoke app away: the Application still needs its AppProject to delete its resources.
echo "==> An app that leaves takes its Application and its AppProject, and leaves its database"
kubectl -n argocd patch application/root --type=merge \
  -p '{"spec":{"source":{"helm":{"valuesObject":{"smokeApp":{"enabled":false}}}}}}'
smoke_app_gone() {
  [[ -z "$(kubectl -n argocd get application/app-template appproject/app-template --ignore-not-found -o name)" ]]
}
retry "the removal of the smoke app and its AppProject" smoke_app_gone
if kubectl -n app-template get deployment/app-template >/dev/null 2>&1; then
  echo "ERROR: the Deployment of the removed app is still there" >&2
  exit 1
fi
kubectl -n app-template get cluster.postgresql.cnpg.io/app-template-postgres
