import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import Approvals from './pages/Approvals'
import Queue from './pages/Queue'

function serve(routes: Record<string, unknown>, status = 200) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string) => new Response(JSON.stringify(routes[path] ?? { detail: 'boom' }), { status })),
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const action = (id: number, type: string, payload: object) => ({
  id, run_id: 1, type, target: id === 1 ? 'doc-123' : 'growth@example.com', payload,
  payload_hash: `h${id}`, status: 'pending', result_ref: null, error: null,
})

describe('Approvals', () => {
  it('shows the destination and the whole payload, with one button per action', async () => {
    serve({
      '/actions': [
        action(1, 'gdoc_append_pulse', { text: 'Line one\nLine two <b>not html</b>' }),
        action(2, 'gmail_create_draft', { subject: 'Weekly pulse', body: 'Full body text' }),
      ],
    })
    render(<Approvals />)
    expect(await screen.findByText('doc-123')).toBeTruthy()
    expect(screen.getByText('growth@example.com')).toBeTruthy()
    expect(screen.getByText(/Line two <b>not html<\/b>/)).toBeTruthy()
    expect(screen.getByText(/Weekly pulse/)).toBeTruthy()
    expect(screen.getByText(/Full body text/)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(2)
    expect(screen.queryByRole('button', { name: /approve all/i })).toBeNull()
  })
})

describe('Queue', () => {
  it('shows flags, the citation, the footer and the canonical explainer note', async () => {
    serve({
      '/questions': [{
        id: 1, text: 'exit load?', status: 'ready', intent: 'factual_fund', received_at: '2026-12-13T10:00:00Z',
        error: null,
        draft: {
          id: 5, version: 1, kind: 'answer', body: 'Exit load is 1%.', citation_url: 'https://amc.example.org/a',
          footer_date: '2026-12-13', rendered: '', status: 'pending',
          flags: ['Flagged: User asked for advice'],
          routing_note: { intent: 'factual_fund', answered_from: 'explainer:3', searched: [] },
        },
      }],
    })
    render(<Queue />)
    const card = (await screen.findByText('exit load?')).closest('article') as HTMLElement
    expect(within(card).getByText('Flagged: User asked for advice')).toBeTruthy()
    expect(within(card).getByRole('link').getAttribute('href')).toBe('https://amc.example.org/a')
    expect(within(card).getByText('Last updated from sources: 2026-12-13')).toBeTruthy()
    expect(within(card).getByText('Answered from canonical explainer')).toBeTruthy()
  })

  it('keeps the edit warnings on screen after the new version loads', async () => {
    const draft = {
      id: 5, version: 1, kind: 'answer', body: 'Exit load is 1%.', citation_url: 'https://amc.example.org/a',
      footer_date: '2026-12-13', rendered: '', status: 'pending', flags: [], routing_note: {},
    }
    let current = draft
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string) => {
        if (path === '/drafts/5/edit') {
          current = { ...draft, version: 2, body: 'Exit load is 2%.' }
          return new Response(JSON.stringify({ ...current, warnings: ['numbers not found: 2'] }))
        }
        const question = { id: 1, text: 'exit load?', status: 'ready', error: null, draft: current }
        return new Response(JSON.stringify([question]))
      }),
    )
    render(<Queue />)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    fireEvent.change(screen.getByLabelText('Reply'), { target: { value: 'Exit load is 2%.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Exit load is 2%.')).toBeTruthy()
    expect(screen.getByText('numbers not found: 2')).toBeTruthy()
  })

  it('shows an error when a request fails', async () => {
    serve({}, 500)
    render(<Queue />)
    expect((await screen.findByRole('alert')).textContent).toContain('boom')
  })
})
