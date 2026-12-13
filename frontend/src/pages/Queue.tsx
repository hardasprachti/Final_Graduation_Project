import { useState, type FormEvent } from 'react'
import { post, useResource, type Draft, type Question } from '../api'
import { Badge, ErrorNote, SourceLink, useAction } from '../ui'

function Note({ draft }: { draft: Draft }) {
  const note = draft.routing_note
  return (
    <details>
      <summary>Routing note</summary>
      <dl>
        <dt>Intent</dt>
        <dd>{note.intent}</dd>
        <dt>Scheme</dt>
        <dd>{note.scheme_id ?? 'none'}</dd>
        <dt>Fact type</dt>
        <dd>{note.fact_type}</dd>
        <dt>Confidence</dt>
        <dd>{note.confidence}</dd>
        <dt>Answered from</dt>
        <dd>{note.answered_from}</dd>
        <dt>Search rounds</dt>
        <dd>{note.rounds}</dd>
        <dt>Documents searched</dt>
        <dd>{note.searched?.join(', ') || 'none'}</dd>
        {note.reviewer && (
          <>
            <dt>Reviewer</dt>
            <dd>{note.reviewer.join('; ')}</dd>
          </>
        )}
      </dl>
    </details>
  )
}

function DraftView({ draft, reload }: { draft: Draft; reload: () => Promise<void> }) {
  const [editing, setEditing] = useState(false)
  const [body, setBody] = useState(draft.body)
  const [url, setUrl] = useState(draft.citation_url)
  const [warnings, setWarnings] = useState<string[]>([])
  const { run, error, pending } = useAction(reload)

  async function save() {
    const saved = await run(async () => {
      const result = await post<Draft>(`/drafts/${draft.id}/edit`, { body, citation_url: url })
      setWarnings(result.warnings ?? [])
    })
    if (saved) setEditing(false)
  }

  // The fields start from the draft as it is now, which may be newer than when this was first shown.
  function edit() {
    setBody(draft.body)
    setUrl(draft.citation_url)
    setWarnings([])
    setEditing(true)
  }

  return (
    <div className="draft">
      <div className="row">
        {draft.flags.map((flag) => (
          <Badge key={flag} tone="warn">
            {flag}
          </Badge>
        ))}
        {draft.routing_note.answered_from?.startsWith('explainer:') && (
          <Badge tone="good">Answered from canonical explainer</Badge>
        )}
        <Badge>{draft.status}</Badge>
      </div>
      {editing ? (
        <>
          <label>
            Reply
            <textarea rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
          </label>
          <label>
            Citation link
            <input value={url} onChange={(e) => setUrl(e.target.value)} />
          </label>
        </>
      ) : (
        <>
          <p className="reply">{draft.body}</p>
          <p>
            <SourceLink url={draft.citation_url} />
          </p>
          <p className="muted">{`Last updated from sources: ${draft.footer_date}`}</p>
        </>
      )}
      {warnings.map((warning) => (
        <p key={warning} className="warning">
          {warning}
        </p>
      ))}
      <ErrorNote message={error} />
      <div className="row">
        {editing ? (
          <>
            <button className="primary" disabled={pending} onClick={save}>
              Save
            </button>
            <button onClick={() => setEditing(false)}>Cancel</button>
          </>
        ) : (
          draft.status !== 'rejected' && (
            <>
              {draft.status === 'pending' && (
                <button
                  className="primary"
                  disabled={pending}
                  onClick={() => run(() => post(`/drafts/${draft.id}/approve`))}
                >
                  Approve
                </button>
              )}
              <button disabled={pending} onClick={edit}>
                Edit
              </button>
              <button disabled={pending} onClick={() => run(() => post(`/drafts/${draft.id}/reject`))}>
                Reject
              </button>
            </>
          )
        )}
      </div>
      <Note draft={draft} />
    </div>
  )
}

export default function Queue() {
  const { data, error, reload } = useResource<Question[]>('/questions', (questions) =>
    questions.some((q) => q.status === 'processing'),
  )
  const [text, setText] = useState('')
  const add = useAction(reload)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (await add.run(() => post('/questions', { text }))) setText('')
  }

  return (
    <section>
      <h1>Investor questions</h1>
      <form onSubmit={submit} className="card">
        <label>
          New question
          <textarea rows={2} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        <button type="submit" className="primary" disabled={!text.trim() || add.pending}>
          Add to queue
        </button>
        <ErrorNote message={add.error} />
      </form>
      <ErrorNote message={error} />
      {data?.length === 0 && <p className="muted">No questions yet.</p>}
      {data?.map((question) => (
        <article key={question.id} className="card">
          <h2>{question.text}</h2>
          {question.status === 'processing' && <p className="muted">Drafting a reply…</p>}
          {question.status === 'failed' && <p className="error">No draft: {question.error}</p>}
          {question.draft && (
            <DraftView key={question.draft.id} draft={question.draft} reload={reload} />
          )}
        </article>
      ))}
    </section>
  )
}
