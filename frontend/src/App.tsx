import { useEffect, useState } from 'react'
import { HashRouter, NavLink, Route, Routes } from 'react-router-dom'
import { UNAUTHORIZED } from './api'
import Approvals from './pages/Approvals'
import Explainers from './pages/Explainers'
import Login from './pages/Login'
import Pulse from './pages/Pulse'
import Queue from './pages/Queue'
import Runs from './pages/Runs'
import Sources from './pages/Sources'

// Hash routes, because /sources, /runs and /explainers are also API paths.
const PAGES = [
  { path: '/', label: 'Queue', element: <Queue /> },
  { path: '/pulse', label: 'Weekly pulse', element: <Pulse /> },
  { path: '/sources', label: 'Sources', element: <Sources /> },
  { path: '/approvals', label: 'Approvals', element: <Approvals /> },
  { path: '/explainers', label: 'Explainers', element: <Explainers /> },
  { path: '/runs', label: 'Runs', element: <Runs /> },
]

export default function App() {
  const [signedOut, setSignedOut] = useState(false)

  useEffect(() => {
    const signOut = () => setSignedOut(true)
    window.addEventListener(UNAUTHORIZED, signOut)
    return () => window.removeEventListener(UNAUTHORIZED, signOut)
  }, [])

  if (signedOut) return <Login onSignedIn={() => setSignedOut(false)} />

  return (
    <HashRouter>
      <nav>
        {PAGES.map((page) => (
          <NavLink key={page.path} to={page.path} end>
            {page.label}
          </NavLink>
        ))}
      </nav>
      <main>
        <Routes>
          {PAGES.map((page) => (
            <Route key={page.path} path={page.path} element={page.element} />
          ))}
        </Routes>
      </main>
    </HashRouter>
  )
}
