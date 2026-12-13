import { useResource, type Claim, type Source } from '../api'
import { Badge, ErrorNote, SourceLink } from '../ui'

export default function Sources() {
  const sources = useResource<Source[]>('/sources')
  const claims = useResource<Claim[]>('/claims')
  return (
    <section>
      <h1>Sources</h1>
      <ErrorNote message={sources.error || claims.error} />
      <h2>Claims and where they came from</h2>
      {claims.data?.length === 0 && <p className="muted">No claims yet.</p>}
      <table>
        <thead>
          <tr>
            <th>Claim</th>
            <th>Used in</th>
            <th>Source</th>
            <th>Last checked</th>
          </tr>
        </thead>
        <tbody>
          {claims.data?.map((c) => (
            <tr key={c.id}>
              <td>
                {c.text} {c.edited && <Badge tone="warn">Reply edited since</Badge>}
              </td>
              <td>
                {c.artifact_type} {c.artifact_id}
              </td>
              <td>
                <SourceLink url={c.source_url} />
              </td>
              <td>{c.last_checked_at}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Official pages</h2>
      <table>
        <thead>
          <tr>
            <th>Page</th>
            <th>Publisher</th>
            <th>Last checked</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          {sources.data?.map((s) => (
            <tr key={s.url}>
              <td>
                {s.title}
                <br />
                <SourceLink url={s.url} />
              </td>
              <td>{s.publisher}</td>
              <td>{s.last_checked_at ?? 'never'}</td>
              <td>
                {s.status === 'failed' ? (
                  <Badge tone="warn">Fetch failed, showing the last good copy</Badge>
                ) : (
                  s.status
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
