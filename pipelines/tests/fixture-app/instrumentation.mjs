// OpenTelemetry of the fixture app, loaded before the server (node --import ./instrumentation.mjs server.mjs).
// Traces and metrics go over OTLP (http/protobuf) to OTEL_EXPORTER_OTLP_ENDPOINT; without it nothing is turned on.
// This is the instrumentation the template (docs/adr/033, phase 3) gives an app: service.name from OTEL_SERVICE_NAME,
// the HTTP server metrics and spans, the Postgres spans and the Node runtime metrics.
import { register } from 'node:module'
import { createAddHookMessageChannel } from 'import-in-the-middle'

const endpoint = process.env.OTEL_EXPORTER_OTLP_ENDPOINT

if (!endpoint || process.env.OTEL_SDK_DISABLED === 'true') {
  console.log(JSON.stringify({ time: new Date().toISOString(), level: 'info', msg: 'OpenTelemetry is off: set OTEL_EXPORTER_OTLP_ENDPOINT' }))
} else {
  // The newer HTTP semantic conventions (http.server.request.duration) must be asked for.
  process.env.OTEL_SEMCONV_STABILITY_OPT_IN ??= 'http'
  const { registerOptions, waitForAllMessagesAcknowledged } = createAddHookMessageChannel()
  register('import-in-the-middle/hook.mjs', import.meta.url, registerOptions)

  const { NodeSDK } = await import('@opentelemetry/sdk-node')
  const { OTLPTraceExporter } = await import('@opentelemetry/exporter-trace-otlp-proto')
  const { OTLPMetricExporter } = await import('@opentelemetry/exporter-metrics-otlp-proto')
  const { PeriodicExportingMetricReader } = await import('@opentelemetry/sdk-metrics')
  const { HttpInstrumentation } = await import('@opentelemetry/instrumentation-http')
  const { PgInstrumentation } = await import('@opentelemetry/instrumentation-pg')
  const { RuntimeNodeInstrumentation } = await import('@opentelemetry/instrumentation-runtime-node')
  const { resourceFromAttributes } = await import('@opentelemetry/resources')

  const sdk = new NodeSDK({
    resource: resourceFromAttributes({ 'service.name': process.env.OTEL_SERVICE_NAME ?? 'fixture-app' }),
    traceExporter: new OTLPTraceExporter(),
    metricReaders: [
      new PeriodicExportingMetricReader({
        exporter: new OTLPMetricExporter(),
        exportIntervalMillis: Number(process.env.OTEL_METRIC_EXPORT_INTERVAL) || 60_000,
      }),
    ],
    instrumentations: [
      // The liveness probe is noise; /readyz is a request like any other.
      new HttpInstrumentation({ ignoreIncomingRequestHook: (req) => req.url === '/healthz' }),
      new PgInstrumentation(),
      new RuntimeNodeInstrumentation(),
    ],
  })
  sdk.start()
  await waitForAllMessagesAcknowledged()
  process.once('SIGTERM', () => {
    sdk.shutdown().catch(() => {})
  })
}
