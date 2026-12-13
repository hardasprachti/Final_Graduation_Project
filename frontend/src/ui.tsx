import { useState, type ReactNode } from 'react'

export function ErrorNote({ message }: { message: string }) {
  return message ? (
    <p className="error" role="alert">
      {message}
    </p>
  ) : null
}

export function Badge({ children, tone }: { children: ReactNode; tone?: 'warn' | 'good' }) {
  return <span className={`badge ${tone ?? ''}`}>{children}</span>
}

/** Only https links are clickable; anything else is shown as text. */
export function SourceLink({ url }: { url: string }) {
  return url.startsWith('https://') ? (
    <a href={url} target="_blank" rel="noreferrer noopener">
      {url}
    </a>
  ) : (
    <span>{url}</span>
  )
}

/** Runs one server call at a time, reports its failure, then reloads. */
export function useAction(after: () => Promise<void> | void) {
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  async function run(call: () => Promise<unknown>) {
    setPending(true)
    setError('')
    let ok = true
    try {
      await call()
    } catch (failure) {
      ok = false
      setError((failure as Error).message)
    }
    await after()
    setPending(false)
    return ok
  }
  return { run, error, pending }
}
