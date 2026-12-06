// The contract of an app (docs/adr/033) in as few lines as possible:
//   /healthz  liveness, 200 while the process runs
//   /readyz   readiness, 200 when the database answers and 503 when it does not, with no body
//   DATABASE_URL from the Secret <app>-postgres-app (key uri), port 8080
import http from 'node:http'
import pg from 'pg'

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 2, connectionTimeoutMillis: 2000 })
pool.on('error', () => {}) // a lost connection must not take the process down; the next /readyz sees it

async function ready() {
  try {
    await pool.query('SELECT 1')
    return true
  } catch {
    return false
  }
}

const server = http.createServer(async (req, res) => {
  if (req.url === '/healthz') {
    res.writeHead(200, { 'content-type': 'text/plain' }).end('ok')
  } else if (req.url === '/readyz') {
    res.writeHead((await ready()) ? 200 : 503).end()
  } else {
    res.writeHead(404).end()
  }
})
server.listen(8080, '0.0.0.0')
process.once('SIGTERM', () => server.close(() => pool.end().finally(() => process.exit(0))))
