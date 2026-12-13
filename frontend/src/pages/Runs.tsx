import { useState, type FormEvent } from 'react'
import { post, request, useResource, type Run } from '../api'
import { Badge, ErrorNote, useAction } from '../ui'

const TONES: Record<string, 'good' | 'warn'> = { done: 'good', completed: 'good', failed: 'warn' }

export default function Runs() {
  const { data, error, reload } = useResource<Run[]>('/runs', (runs) => runs.some((r) => r.status === 'running'))
  const [file, setFile] = useState<File | null>(null)
  const [uploaded, setUploaded] = useState('')
  const action = useAction(reload)

  function upload(event: FormEvent) {
    event.preventDefault()
    if (!file) return
    const form = new FormData()
    form.append('file', file)
    setUploaded('')
    void action.run(async () => {
      const result = await request<{ stored: number; skipped: number }>('/reviews/upload', {
        method: 'POST',
        body: form,
      })
      setUploaded(`Stored ${result.stored} reviews, skipped ${result.skipped}.`)
    })
  }

  return (
    <section>
      <h1>Weekly runs</h1>
      <form onSubmit={upload} className="card">
        <label>
          Play Store reviews (CSV)
          <input type="file" accept=".csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </label>
        <div className="row">
          <button type="submit" disabled={!file || action.pending}>
            Upload
          </button>
          <button
            type="button"
            className="primary"
            disabled={action.pending}
            onClick={() => action.run(() => post('/runs/weekly'))}
          >
            Run now
          </button>
        </div>
        {uploaded && <p>{uploaded}</p>}
        <ErrorNote message={action.error} />
      </form>
      <ErrorNote message={error} />
      {data?.map((run) => (
        <article key={run.id} className="card">
          <div className="row">
            <h2>
              {run.iso_week}, version {run.version}
            </h2>
            <Badge tone={TONES[run.status]}>{run.status}</Badge>
          </div>
          <div className="row">
            {run.steps.map((step) => (
              <Badge key={step.name} tone={TONES[step.status]}>
                {step.name}: {step.status}
              </Badge>
            ))}
          </div>
          {run.error && <p className="error">{run.error}. Press Run now to resume.</p>}
          {run.failed_sources.length > 0 && (
            <p className="warning">Could not fetch: {run.failed_sources.join(', ')}</p>
          )}
        </article>
      ))}
    </section>
  )
}
