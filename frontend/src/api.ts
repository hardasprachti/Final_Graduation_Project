import { useCallback, useEffect, useState } from 'react'

export type Draft = {
  id: number
  version: number
  kind: string
  body: string
  citation_url: string
  footer_date: string
  rendered: string
  flags: string[]
  status: string
  warnings?: string[]
  routing_note: {
    intent?: string
    scheme_id?: string | null
    fact_type?: string
    confidence?: number
    answered_from?: string
    rounds?: number
    searched?: string[]
    reviewer?: string[]
  }
}
export type Question = {
  id: number
  text: string
  status: string
  intent: string | null
  received_at: string
  error: string | null
  draft: Draft | null
}
export type Theme = { id: number; label: string; description: string; review_count: number; rank: number | null }
export type PulseSummary = { id: number; iso_week: string; version: number; status: string }
export type Pulse = PulseSummary & {
  run_id: number
  content: string
  flags: string[]
  words: number
  themes: Theme[]
  warnings?: string[]
}
export type Review = { id: number; rating: number; date: string; app_version: string | null; text: string }
export type Source = {
  url: string
  title: string
  publisher: string
  last_checked_at: string | null
  status: string
}
export type Claim = {
  id: number
  artifact_type: string
  artifact_id: number
  text: string
  source_url: string
  last_checked_at: string | null
  edited: boolean
}
export type Action = {
  id: number
  type: string
  target: string
  payload: Record<string, string>
  payload_hash: string
  status: string
  result_ref: string | null
  error: string | null
}
export type Bullet = { text: string; source_url: string; chunk_id: number }
export type Explainer = {
  id: number
  status: string
  fact_type: string
  scheme_id: string | null
  topic: string
  reuse_count: number
  version: number
  bullets: Bullet[]
}
export type Run = {
  id: number
  iso_week: string
  version: number
  status: string
  error: string | null
  steps: { name: string; status: string }[]
  failed_sources: string[]
}

export const UNAUTHORIZED = 'app:unauthorized'

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, options)
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event(UNAUTHORIZED))
    const detail = data?.detail ?? `request failed (${response.status})`
    throw new Error(
      Array.isArray(detail) ? detail.map((d) => (typeof d === 'string' ? d : d.msg)).join('; ') : detail,
    )
  }
  return data as T
}

export function post<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

/** Loads a path, and polls every 3 seconds while anything is still processing. */
export function useResource<T>(path: string | null, busy?: (data: T) => boolean) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')

  const reload = useCallback(async () => {
    if (!path) return
    try {
      setData(await request<T>(path))
      setError('')
    } catch (failure) {
      setError((failure as Error).message)
    }
  }, [path])

  useEffect(() => {
    void reload()
  }, [reload])

  const polling = Boolean(data && busy?.(data))
  useEffect(() => {
    if (!polling) return
    const timer = setInterval(() => void reload(), 3000)
    return () => clearInterval(timer)
  }, [polling, reload])

  return { data, error, reload }
}
