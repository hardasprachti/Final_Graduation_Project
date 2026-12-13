import { useState } from 'react'
import { post, useResource, type Bullet, type Explainer } from '../api'
import { Badge, ErrorNote, SourceLink, useAction } from '../ui'

const TONES: Record<string, 'good' | 'warn'> = { active: 'good', stale: 'warn' }

function ExplainerCard({ explainer, reload }: { explainer: Explainer; reload: () => Promise<void> }) {
  const [draft, setDraft] = useState<Bullet[] | null>(null)
  const { run, error, pending } = useAction(reload)
  const live = explainer.status === 'draft' || explainer.status === 'active'
  const path = `/explainers/${explainer.id}`

  async function save() {
    if (await run(() => post(`${path}/edit`, { bullets: draft }))) setDraft(null)
  }

  function change(index: number, text: string) {
    setDraft((current) => current?.map((b, i) => (i === index ? { ...b, text } : b)) ?? null)
  }

  return (
    <article className="card">
      <div className="row">
        <Badge tone={TONES[explainer.status]}>{explainer.status}</Badge>
        <h2>{explainer.topic}</h2>
        <span className="muted">reused {explainer.reuse_count} times</span>
      </div>
      <ul>
        {(draft ?? explainer.bullets).map((bullet, index) => (
          <li key={index}>
            {draft ? (
              <textarea
                rows={2}
                aria-label={`Bullet ${index + 1}`}
                value={bullet.text}
                onChange={(e) => change(index, e.target.value)}
              />
            ) : (
              bullet.text
            )}
            <br />
            <SourceLink url={bullet.source_url} />
          </li>
        ))}
      </ul>
      <ErrorNote message={error} />
      {live && (
        <div className="row">
          {draft ? (
            <>
              <button className="primary" disabled={pending} onClick={save}>
                Save
              </button>
              <button onClick={() => setDraft(null)}>Cancel</button>
            </>
          ) : (
            <>
              {explainer.status === 'draft' && (
                <button className="primary" disabled={pending} onClick={() => run(() => post(`${path}/approve`))}>
                  Approve
                </button>
              )}
              <button onClick={() => setDraft(explainer.bullets)}>Edit</button>
              <button disabled={pending} onClick={() => run(() => post(`${path}/withdraw`))}>
                Withdraw
              </button>
            </>
          )}
        </div>
      )}
    </article>
  )
}

export default function Explainers() {
  const { data, error, reload } = useResource<Explainer[]>('/explainers')
  return (
    <section>
      <h1>Canonical explainers</h1>
      <p className="muted">Active explainers are reused by reply drafts before any new search.</p>
      <ErrorNote message={error} />
      {data?.length === 0 && <p className="muted">No explainers yet.</p>}
      {data?.map((explainer) => (
        <ExplainerCard key={explainer.id} explainer={explainer} reload={reload} />
      ))}
    </section>
  )
}
