import { useEffect, useState } from 'react'

// The status endpoint and downloads exist only on the Hatch site (it has the server and the data file).
const HATCH = import.meta.env.VITE_RUNTIME_DATA === '1'
const BASE = import.meta.env.BASE_URL

const fmtQ = q => (q ? q.replace('_', ' ') : '—')

// 'Q3_2026' -> 'Q2 2026' (n quarters earlier)
function quarterBack(q, n) {
  if (!q) return null
  let qi = parseInt(q.split('_')[0].slice(1), 10)
  let y = parseInt(q.split('_')[1], 10)
  for (let i = 0; i < n; i++) { qi -= 1; if (qi === 0) { qi = 4; y -= 1 } }
  return `Q${qi} ${y}`
}

const fmtTime = iso => (iso
  ? new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' })
  : '—')

const fmtBytes = b => (b == null ? '—' : b > 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.round(b / 1024)} KB`)

// One line under the charts: the figures above mix companies on different quarters.
export function AsOfNote({ rows, latestQuarter }) {
  if (!rows?.length) return null
  const known = rows.filter(r => r._behind != null)
  if (!known.length) return null
  const current = known.filter(r => r._behind === 0).length
  if (current === rows.length) return null   // nothing to explain
  const pct = Math.round((100 * current) / rows.length)
  return (
    <p className="asof-note">
      Each company is scored on its own latest quarter, so these figures mix quarters.
      {' '}{pct}% of the {rows.length.toLocaleString()} companies shown are on {fmtQ(latestQuarter)};
      the rest are up to 2 quarters behind (see the As of column).
    </p>
  )
}

export default function DataStatusPage({ modelData }) {
  const [status, setStatus] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    if (!HATCH) return
    fetch(`${BASE}api/status`, { cache: 'no-store' })
      .then(r => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then(setStatus)
      .catch(e => setError(e.message))
  }, [])

  if (!HATCH) {
    return (
      <div className="secondary-page">
        <div className="methodology-text">
          <h3 className="methodology-title">Data status</h3>
          <p>Publish and download history, quarter coverage and the data download are available on the WSJ Pro Hatch site.</p>
        </div>
      </div>
    )
  }
  if (error) return <div className="error-banner">Could not load data status ({error}).</div>
  if (!status) return <div className="loading"><div className="spin-ring" />Loading data status…</div>

  const d = status.data || {}
  const counts = d.as_of_counts
  const total = counts ? Object.values(counts).reduce((a, b) => a + b, 0) : 0
  const lq = d.latest_quarter
  const rows = counts ? [
    ['On the newest quarter', fmtQ(lq), counts.current],
    ['One quarter behind', quarterBack(lq, 1), counts['1_behind']],
    ['Two or more quarters behind', `${quarterBack(lq, 2) || ''} or earlier`, counts['2_plus_behind']],
    ['No data within 2 quarters (not scored)', '—', counts.no_recent_data],
  ] : []
  const base = `${BASE}api/download`

  return (
    <div className="secondary-page">
      <div className="methodology-text">
        <h3 className="methodology-title">Data status</h3>
        <p>
          New quarterly data arrives company by company over about three months, so each company is scored on its
          own latest quarter. Summaries and charts cover all companies, whichever quarter each one is on.
        </p>
      </div>

      <div className="status-grid">
        <div className="status-card">
          <div className="status-label">Last published to this site</div>
          <div className="status-value">{fmtTime(status.last_publish?.at)}</div>
          <div className="status-sub">data generated {fmtTime(d.generated_at)}</div>
        </div>
        <div className="status-card">
          <div className="status-label">Last downloaded</div>
          <div className="status-value">{status.last_download ? fmtTime(status.last_download.at) : 'Never'}</div>
          <div className="status-sub">{status.last_download ? `via ${status.last_download.via}` : 'no download recorded yet'}</div>
        </div>
        <div className="status-card">
          <div className="status-label">Newest quarter in the data</div>
          <div className="status-value">{fmtQ(lq)}</div>
          <div className="status-sub">last complete quarter: {fmtQ(d.complete_quarter)}</div>
        </div>
        <div className="status-card">
          <div className="status-label">Companies in the file</div>
          <div className="status-value">{d.n_companies?.toLocaleString() ?? '—'}</div>
          <div className="status-sub">{fmtBytes(d.bytes)}</div>
        </div>
      </div>

      <div className="table-card">
        <h4 className="status-heading">Where each company's data stands</h4>
        {counts ? (
          <table className="secondary-page-table">
            <thead><tr><th>Group</th><th>Quarter</th><th>Companies</th><th>Share</th></tr></thead>
            <tbody>
              {rows.map(([label, q, n]) => (
                <tr key={label}><td>{label}</td><td>{q}</td><td>{n.toLocaleString()}</td><td>{total ? `${((100 * n) / total).toFixed(1)}%` : '—'}</td></tr>
              ))}
            </tbody>
          </table>
        ) : <p className="status-note">The quarter breakdown appears after the next model run.</p>}
      </div>

      <div className="table-card">
        <h4 className="status-heading">Download</h4>
        <p className="status-note">
          Everything the front end needs: every company's scores, history, indicator toggles and financials, plus the
          field definitions.
        </p>
        <p className="status-links">
          <a className="status-btn" href={`${base}/model_data`}>model_data.json</a>
          <a className="status-btn" href={`${base}/model_data?format=gz`}>model_data.json.gz</a>
          <a className="status-btn status-btn--alt" href={`${base}/data_dictionary`}>data_dictionary.md</a>
        </p>
      </div>

      <div className="table-card">
        <h4 className="status-heading">Publish history</h4>
        <table className="secondary-page-table">
          <thead><tr><th>Published</th><th>Data generated</th><th>Companies</th><th>Newest quarter</th><th>Size</th></tr></thead>
          <tbody>
            {status.publishes.map((p, i) => (
              <tr key={i}><td>{fmtTime(p.at)}{p.seeded ? ' (approx.)' : ''}</td><td>{fmtTime(p.generated_at)}</td><td>{p.companies?.toLocaleString()}</td><td>{fmtQ(p.latest_quarter)}</td><td>{fmtBytes(p.bytes)}</td></tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="table-card">
        <h4 className="status-heading">Download history</h4>
        {status.downloads.length ? (
          <table className="secondary-page-table">
            <thead><tr><th>Downloaded</th><th>Via</th><th>Format</th><th>Data generated</th><th>Size</th></tr></thead>
            <tbody>
              {status.downloads.map((x, i) => (
                <tr key={i}><td>{fmtTime(x.at)}</td><td>{x.via}</td><td>{x.format}</td><td>{fmtTime(x.generated_at)}</td><td>{fmtBytes(x.bytes)}</td></tr>
              ))}
            </tbody>
          </table>
        ) : <p className="status-note">No downloads recorded yet.</p>}
      </div>
    </div>
  )
}
