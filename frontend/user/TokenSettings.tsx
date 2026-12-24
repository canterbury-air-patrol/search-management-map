import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Container, Form, Table } from 'react-bootstrap'

import { HttpError, smmGetJSON, smmPost } from '../ajax'
import { formatLocalDateTime } from '../format'
import { SMMTopBar } from '../menu/topbar'

type Choices = Record<string, [number, string][]>
interface Token {
  id: number
  name: string
  description?: string
  prefix: string
  scope_type: string
  asset_id: number | null
  mission_id: number | null
  organization_id: number | null
  can_read: boolean
  can_write: boolean
  can_admin: boolean
  expires: string | null
  last_used: string | null
  revoked: boolean
  token?: string
}

const scopes: Record<string, string> = {
  asset: 'One asset',
  mission: 'One mission',
  org: 'One organization',
  all_assets: 'All assets',
  all_missions: 'All missions',
  all_orgs: 'All organizations',
  global: 'Global'
}
const resource: Record<string, string> = { asset: 'asset', mission: 'mission', org: 'organization', all_assets: 'organization', all_missions: 'organization' }

function IssueForm({ choices, busy, onIssue }: { choices: Choices; busy: boolean; onIssue: (data: URLSearchParams) => void }) {
  const [scope, setScope] = useState('asset')
  const [write, setWrite] = useState(false)
  const field = resource[scope]
  const optional = scope.startsWith('all_')
  return (
    <Card body className="mb-4">
      <h2 className="h5">Issue a token</h2>
      <Form
        onSubmit={(event) => {
          event.preventDefault()
          const form = event.currentTarget
          const data = new URLSearchParams()
          new FormData(form).forEach((value, key) => data.set(key, String(value)))
          for (const key of ['description', 'name']) data.set(key, (data.get(key) ?? '').trim())
          if (field) {
            const id = field + '_id'
            // Match Django's integer parsing without rounding large IDs.
            data.set(id, (data.get(id) ?? '').replace(/^0+(?=\d)/, ''))
          }
          for (const key of ['can_read', 'can_write', 'can_admin']) data.set(key, String(data.has(key)))
          const expiry = data.get('expires')
          if (expiry) data.set('expires', new Date(expiry).toISOString())
          onIssue(data)
        }}
      >
        <fieldset disabled={busy}>
          <div className="row g-3">
            <Form.Group className="col-md-4" controlId="name">
              <Form.Label>Name</Form.Label>
              <Form.Control name="name" required maxLength={255} placeholder="Boat tracker" />
            </Form.Group>
            <Form.Group className="col-md-4" controlId="scope">
              <Form.Label>Scope</Form.Label>
              <Form.Select name="scope_type" value={scope} onChange={(e) => setScope(e.target.value)}>
                {Object.entries(scopes).map(([id, name]) => (
                  <option key={id} value={id}>
                    {name}
                  </option>
                ))}
              </Form.Select>
            </Form.Group>
            {field && (
              <Form.Group key={scope} className="col-md-4" controlId="resource">
                <Form.Label>
                  {field} ID{optional ? ' (optional)' : ''}
                </Form.Label>
                <Form.Control name={field + '_id'} type="number" min={1} required={!optional} list="resources" placeholder="Select or enter an ID" />
                <datalist id="resources">
                  {choices[field]?.map(([id, label]) => (
                    <option key={id} value={id}>
                      {label}
                    </option>
                  ))}
                </datalist>
              </Form.Group>
            )}
            <Form.Group className="col-12" controlId="description">
              <Form.Label>Description (optional)</Form.Label>
              <Form.Control name="description" maxLength={500} placeholder="Device or integration details" />
              <Form.Text>Use operational details only. Keep secrets and personal information out of this field.</Form.Text>
            </Form.Group>
            <Form.Group className="col-md-4" controlId="expires">
              <Form.Label>Expires (local time)</Form.Label>
              <Form.Control type="datetime-local" name="expires" />
              <Form.Text>Leave blank for the server default.</Form.Text>
            </Form.Group>
            <div className="col-md-8">
              <p className="mb-2">Permissions</p>
              <Form.Check inline id="read" name="can_read" label="Read" defaultChecked />
              <Form.Check inline id="write" name="can_write" label="Write" checked={write} onChange={(e) => setWrite(e.target.checked)} />
              <Form.Check inline key={String(write)} id="admin" name="can_admin" disabled={!write} label="Admin" />
            </div>
          </div>
          <Button type="submit" className="mt-3">
            Create token
          </Button>
        </fieldset>
      </Form>
    </Card>
  )
}

export function TokenSettings({ choices }: { choices: Choices }) {
  const [now, setNow] = useState(Date.now)
  const [tokens, setTokens] = useState<Token[] | null>()
  const [issued, setIssued] = useState<Token>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [formId, setFormId] = useState(0)
  const rotationsRef = useRef(new Map<string, URLSearchParams>())
  const [previous, setPrevious] = useState<Token>()
  const pendingRef = useRef(new Map<string, string>())

  function refresh() {
    return smmGetJSON<{ tokens: Token[] }>('/tokens/')
      .then((result) => setTokens(result.tokens))
      .catch(() => {
        setTokens(null)
      })
  }
  useEffect(() => {
    void refresh()
    const timer = setInterval(() => setNow(Date.now()), 30000)
    return () => clearInterval(timer)
  }, [])

  async function submit(action: 'issue' | 'revoke-all' | number, data: URLSearchParams, source?: Token) {
    const issue = action === 'issue'
    const url = source ? rotationUrl(source) : issue ? '/tokens/' : action === 'revoke-all' ? '/tokens/revoke-all/' : '/tokens/' + action + '/revoke/'
    setBusy(true)
    setError('')
    let message = ''
    try {
      const body = url + '?' + data.toString()
      let headers
      if (issue) {
        const key = pendingRef.current.get(body) ?? crypto.getRandomValues(new Uint32Array(4)).join('-')
        pendingRef.current.set(body, key)
        headers = { 'Idempotency-Key': key }
      }
      const result = JSON.parse(
        await smmPost(
          url,
          data,
          undefined,
          (reason) => {
            if (reason && typeof reason === 'object' && 'error' in reason) message = String(reason.error)
          },
          headers
        )
      )
      if (issue) {
        if (!result.id) throw new Error()
        pendingRef.current.delete(body)
        rotationsRef.current.delete(url)
        setPrevious(source)
        setIssued(result)
        if (result.token && !source) setFormId((id) => id + 1)
      } else if (action === 'revoke-all' || action === issued?.id) setIssued(undefined)
      else if (action === previous?.id) setPrevious(undefined)
      await refresh()
    } catch (failure) {
      // A gateway can return JSON even when issuance committed. Keep the exact proposal for retries.
      if (source) {
        if (failure instanceof HttpError && [400, 409, 410].includes(failure.status)) rotationsRef.current.delete(url)
        else message = ''
      }
      setError(message || (issue ? 'No confirmation received. Retry with the same fields to avoid a duplicate.' : 'Could not revoke. Refresh to verify the current status.'))
      if (issue && !message) await refresh()
    } finally {
      setBusy(false)
    }
  }

  function rotationUrl(token: Token) {
    return '/tokens/' + token.id + '/rotate/'
  }

  async function rotate(token: Token) {
    const url = rotationUrl(token)
    setBusy(true)
    try {
      let data = rotationsRef.current.get(url)
      if (!data) {
        const preview = await smmGetJSON<{ expires: string | null }>(url)
        data = new URLSearchParams({ confirm: 'yes', expires: preview.expires ?? '' })
      }
      const expiry = formatLocalDateTime(data.get('expires')) || 'no expiry'
      if (window.confirm('Replace ' + token.name + ' (' + token.prefix + ') with the same permissions and ' + expiry + '? Revoke the original separately after testing.')) {
        rotationsRef.current.set(url, data)
        await submit('issue', data, token)
      }
    } catch {
      setError('Could not preview rotation. Refresh and try again.')
    } finally {
      setBusy(false)
    }
  }

  function revoke(token: Token) {
    if (window.confirm('Revoke ' + token.name + ' (' + token.prefix + ')? Connected clients will lose access.')) void submit(token.id, new URLSearchParams())
  }
  async function revokeAll() {
    setBusy(true)
    try {
      const preview = await smmGetJSON<{ count: number; warning: string }>('/tokens/revoke-all/')
      if (window.confirm('Revoke all ' + preview.count + ' tokens? ' + preview.warning)) await submit('revoke-all', new URLSearchParams({ confirm: 'yes' }))
    } catch {
      setError('Could not preview revocation. No tokens were changed.')
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <SMMTopBar />
      <Container as="main" className="py-4">
        <p className="text-secondary mb-1">Account settings</p>
        <h1>API tokens</h1>
        <p>Use one token per device or integration. Grant only the access it needs.</p>
        {error && <Alert variant="danger">{error}</Alert>}
        {issued && (
          <Alert variant={issued.token ? 'success' : 'warning'} dismissible onClose={() => setIssued(undefined)}>
            {issued.token ? (
              <>
                <strong>Save the secret for {issued.name} now.</strong> It will only appear once.<code className="d-block text-break user-select-all mt-2">{issued.token}</code>
              </>
            ) : (
              <>
                This request already created {issued.name} ({issued.prefix}). Its secret cannot be recovered.{' '}
                {!issued.revoked && (
                  <Button variant="outline-danger" disabled={busy} onClick={() => revoke(issued)}>
                    Revoke before replacing
                  </Button>
                )}{' '}
                {previous ? 'Choose Rotate on the original token again for a replacement.' : 'Submit the form again for a replacement.'}
              </>
            )}
            {previous && issued.token && (
              <p>
                Verify the new token on your device, then{' '}
                <Button size="sm" variant="outline-danger" disabled={busy} onClick={() => revoke(previous)}>
                  Retire {previous.prefix}
                </Button>
              </p>
            )}
          </Alert>
        )}
        <IssueForm key={formId} choices={choices} busy={busy || !tokens} onIssue={(data) => void submit('issue', data)} />
        <div className="d-flex align-items-center justify-content-between mb-3">
          <h2 className="h4 mb-0">Your tokens</h2>
          <Button variant="outline-danger" disabled={busy || tokens === undefined} onClick={() => void revokeAll()}>
            Revoke all
          </Button>
        </div>
        {tokens === null ? (
          <Alert variant="warning">
            Could not load tokens.{' '}
            <Button
              disabled={busy}
              onClick={() => {
                setBusy(true)
                void refresh().finally(() => setBusy(false))
              }}
            >
              Retry loading tokens
            </Button>
          </Alert>
        ) : !tokens ? (
          <p>Loading tokens…</p>
        ) : tokens.length === 0 ? (
          <p>No tokens issued.</p>
        ) : (
          <Table responsive hover className="align-middle">
            <thead>
              <tr>
                {['Name', 'Scope', 'Permissions', 'Expires', 'Last used', 'Status', 'Actions'].map((label) => (
                  <th key={label}>{label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {tokens.map((token) => (
                <tr key={token.id}>
                  <td className="text-break">
                    <strong>{token.name}</strong>
                    <br />
                    <code>{token.prefix}</code>
                    {token.description && <div className="small text-secondary">{token.description}</div>}
                  </td>
                  <td>
                    {scopes[token.scope_type]} {token.mission_id ?? token.asset_id}
                    {token.organization_id && ' · Org ' + token.organization_id}
                  </td>
                  <td>{[token.can_read && 'Read', token.can_write && 'Write', token.can_admin && 'Admin'].filter(Boolean).join(', ') || 'None'}</td>
                  <td>{formatLocalDateTime(token.expires) || 'No expiry'}</td>
                  <td>{formatLocalDateTime(token.last_used) || 'Never used'}</td>
                  <td>{token.revoked ? 'Revoked' : token.expires && Date.parse(token.expires) <= now ? 'Expired' : 'Active'}</td>
                  <td>
                    {!token.revoked && (
                      <>
                        <Button size="sm" variant="outline-primary" className="me-2" disabled={busy} onClick={() => void rotate(token)}>
                          Rotate
                        </Button>
                        <Button size="sm" variant="outline-danger" disabled={busy} onClick={() => revoke(token)}>
                          Revoke
                        </Button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Container>
    </>
  )
}
