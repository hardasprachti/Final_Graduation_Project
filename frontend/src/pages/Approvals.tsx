import { post, useResource, type Action } from '../api'
import { Badge, ErrorNote, useAction } from '../ui'

const LABELS: Record<string, string> = {
  gdoc_append_pulse: 'Append the pulse to the Google Doc',
  gdoc_append_explainer: 'Append the explainer to the Google Doc',
  gmail_create_draft: 'Create a Gmail draft (it is not sent)',
}

function ActionCard({ action, reload }: { action: Action; reload: () => Promise<void> }) {
  const { run, error, pending } = useAction(reload)
  const open = action.status === 'pending'
  return (
    <article className="card">
      <h2>{LABELS[action.type] ?? action.type}</h2>
      <p>
        {action.type === 'gmail_create_draft' ? 'Recipient: ' : 'Document ID: '}
        <strong>{action.target || 'not configured'}</strong> <Badge>{action.status}</Badge>
      </p>
      {Object.entries(action.payload).map(([name, value]) => (
        <div key={name}>
          <h3>{name}</h3>
          <pre>{value}</pre>
        </div>
      ))}
      {action.error && <p className="error">{action.error}</p>}
      {action.result_ref && <p className="muted">Reference: {action.result_ref}</p>}
      <ErrorNote message={error} />
      <div className="row">
        {open && (
          <button
            className="primary"
            disabled={pending || !action.target}
            onClick={() =>
              run(() => post(`/actions/${action.id}/approve`, { payload_hash: action.payload_hash }))
            }
          >
            Approve
          </button>
        )}
        {(open || action.status === 'failed') && (
          <button disabled={pending} onClick={() => run(() => post(`/actions/${action.id}/reject`))}>
            Reject
          </button>
        )}
      </div>
    </article>
  )
}

export default function Approvals() {
  const { data, error, reload } = useResource<Action[]>('/actions', (actions) =>
    actions.some((a) => a.status === 'executing'),
  )
  return (
    <section>
      <h1>Approvals</h1>
      <p className="muted">Each write is approved on its own. Nothing is written until you press its button.</p>
      <ErrorNote message={error} />
      {data?.length === 0 && <p className="muted">Nothing is waiting. Approve a pulse first.</p>}
      {data
        ?.slice()
        .reverse()
        .map((action) => <ActionCard key={action.id} action={action} reload={reload} />)}
    </section>
  )
}
