import { useState, type FormEvent } from 'react'
import { post } from '../api'
import { ErrorNote } from '../ui'

export default function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')

  async function submit(event: FormEvent) {
    event.preventDefault()
    try {
      await post('/auth/login', { password })
      onSignedIn()
    } catch (failure) {
      setError((failure as Error).message)
    }
  }

  return (
    <main className="login">
      <h1>Support and feedback loop</h1>
      <form onSubmit={submit}>
        <label>
          Password
          <input type="password" value={password} autoFocus onChange={(e) => setPassword(e.target.value)} />
        </label>
        <button type="submit" className="primary">
          Sign in
        </button>
      </form>
      <ErrorNote message={error} />
    </main>
  )
}
