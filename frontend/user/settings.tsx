import '../page-shell'
import { createRoot } from 'react-dom/client'
import { TokenSettings } from './TokenSettings'

const choices = JSON.parse(document.getElementById('token-choices')!.textContent!)
createRoot(document.getElementById('root')!).render(<TokenSettings choices={choices} />)
