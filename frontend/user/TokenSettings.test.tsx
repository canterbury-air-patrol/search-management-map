import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { TokenSettings } from './TokenSettings'

const item = { id: 1, name: 'Tracker', prefix: 'smm_example', scope_type: 'asset', asset_id: 42, can_write: true, can_read: false, revoked: false }
const request = vi.fn()

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  request.mockReset()
})

function show() {
  document.cookie = 'csrftoken=csrf'
  vi.stubGlobal('fetch', request)
  render(<TokenSettings choices={{ asset: [[42, 'Boat']] }} />)
}

async function fill() {
  await screen.findByText('No tokens issued.')
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Tracker' } })
  fireEvent.change(screen.getByLabelText('asset ID'), { target: { value: '42' } })
  expect(screen.getByLabelText('Admin')).toBeDisabled()
  fireEvent.click(screen.getByLabelText('Write'))
  expect(screen.getByLabelText('Admin')).toBeEnabled()
  fireEvent.click(screen.getByLabelText('Read'))
  fireEvent.click(screen.getByText('Create token'))
}

it('displays the issued secret once and confirms revocation by name', async () => {
  request
    .mockResolvedValueOnce(Response.json({ tokens: [] }))
    .mockResolvedValueOnce(Response.json({ ...item, token: 'secret-value' }, { status: 201 }))
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
  show()
  await fill()
  expect(await screen.findByText('secret-value')).toBeVisible()
  expect(await screen.findByText('Never used')).toBeVisible()
  expect(request.mock.calls[1]![1].body.get('can_read')).toBe('false')
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  fireEvent.click(screen.getByText('Revoke'))
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Tracker'))
  expect(request).toHaveBeenCalledTimes(3)
  request.mockResolvedValueOnce(Response.json({ status: 'revoked' })).mockResolvedValueOnce(Response.json({ tokens: [{ ...item, revoked: true }] }))
  fireEvent.click(screen.getByText('Revoke'))
  expect(await screen.findByText('Revoked')).toBeVisible()
  expect(screen.queryByText('secret-value')).toBeNull()
})

it('reuses the key on timeout and offers retirement when the secret was lost', async () => {
  request
    .mockResolvedValueOnce(Response.json({ tokens: [] }))
    .mockRejectedValueOnce(new Error('timeout'))
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
    .mockResolvedValueOnce(Response.json({ error: 'Invalid name' }, { status: 400 }))
    .mockResolvedValueOnce(Response.json(item))
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
  show()
  await fill()
  await screen.findByText(/No confirmation/)
  expect(await screen.findByText('Active')).toBeVisible()
  fireEvent.change(screen.getByLabelText('Description (optional)'), { target: { value: '  ' } })
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: ' ' } })
  fireEvent.click(screen.getByText('Create token'))
  await screen.findByText('Invalid name')
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: ' Tracker ' } })
  fireEvent.change(screen.getByLabelText('asset ID'), { target: { value: '0042' } })
  fireEvent.click(screen.getByText('Create token'))
  expect(await screen.findByText('Revoke before replacing')).toBeVisible()
  const key = request.mock.calls[1]![1].headers['Idempotency-Key']
  expect(key).toBeTruthy()
  expect(request.mock.calls[4]![1].headers['Idempotency-Key']).toBe(key)
})

it('previews revocation even if the refreshed list missed the timed-out creation', async () => {
  request
    .mockResolvedValueOnce(Response.json({ tokens: [] }))
    .mockRejectedValueOnce(new Error('timeout'))
    .mockResolvedValueOnce(Response.json({ tokens: [] }))
    .mockResolvedValueOnce(Response.json({ count: 1, warning: 'Devices will disconnect.' }))
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  show()
  await fill()
  await screen.findByText(/No confirmation/)
  await waitFor(() => expect(screen.getByText('Revoke all')).toBeEnabled())
  fireEvent.click(screen.getByText('Revoke all'))
  await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.stringContaining('1 tokens')))
})

it('keeps the replacement secret visible when retiring an older token', async () => {
  const old = { ...item, id: 2, prefix: 'smm_old' }
  request
    .mockResolvedValueOnce(Response.json({ tokens: [] }))
    .mockResolvedValueOnce(Response.json({ ...item, token: 'replacement' }, { status: 201 }))
    .mockResolvedValueOnce(Response.json({ tokens: [item, old] }))
    .mockResolvedValueOnce(Response.json({ status: 'revoked' }))
    .mockResolvedValueOnce(Response.json({ tokens: [item, { ...old, revoked: true }] }))
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  await fill()
  fireEvent.click((await screen.findAllByText('Revoke'))[1]!)
  await screen.findByText('Revoked')
  expect(request.mock.calls[3]![0]).toBe('/tokens/2/revoke/')
  expect(screen.getByText('replacement')).toBeVisible()
})

it('retains the retry key when both issuance and the inventory refresh time out', async () => {
  request
    .mockResolvedValueOnce(Response.json({ tokens: [] }))
    .mockRejectedValueOnce(new Error('timeout'))
    .mockRejectedValueOnce(new Error('timeout'))
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
    .mockResolvedValueOnce(Response.json(item))
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
  show()
  await fill()
  fireEvent.click(await screen.findByText('Retry loading tokens'))
  await screen.findByText('Active')
  fireEvent.click(screen.getByText('Create token'))
  await screen.findByText('Revoke before replacing')
  expect(request.mock.calls[4]![1].headers['Idempotency-Key']).toBe(request.mock.calls[1]![1].headers['Idempotency-Key'])
})

it('shows validation failures and restricts visible resources to the scope', async () => {
  request.mockResolvedValueOnce(Response.json({ tokens: [] })).mockResolvedValueOnce(Response.json({ error: 'Unknown asset' }, { status: 400 }))
  show()
  await fill()
  await screen.findByText('Unknown asset')
  fireEvent.change(screen.getByLabelText('Scope'), { target: { value: 'mission' } })
  expect(screen.queryByLabelText('asset ID')).toBeNull()
  expect(screen.getByLabelText('mission ID')).toBeRequired()
})

it('previews the account count before revoking all tokens', async () => {
  request
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
    .mockResolvedValueOnce(Response.json({ count: 1, warning: 'Devices will disconnect.' }))
    .mockResolvedValueOnce(Response.json({ revoked: 1 }))
    .mockResolvedValueOnce(Response.json({ tokens: [{ ...item, revoked: true }] }))
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  await screen.findByText('Active')
  fireEvent.click(screen.getByText('Revoke all'))
  await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.stringContaining('1 tokens')))
  await screen.findByText('Revoked')
  expect(request.mock.calls[2]![1].body.get('confirm')).toBe('yes')
})

it.each(['timeout', 'JSON 504'])('keeps the same rotation proposal and key after a %s', async (failure) => {
  request
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
    .mockResolvedValueOnce(Response.json({ expires: '2030-01-01T00:00:00Z' }))
    .mockImplementationOnce(async () => {
      if (failure === 'timeout') throw new Error('timeout')
      return Response.json({ error: 'Gateway timeout' }, { status: 504 })
    })
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
    .mockResolvedValueOnce(Response.json({ ...item, id: 2 }))
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  fireEvent.click(await screen.findByText('Rotate'))
  await screen.findByText(/No confirmation/)
  fireEvent.click(screen.getByText('Rotate'))
  await screen.findByText('Revoke before replacing')
  expect(request.mock.calls[2]![1].body.get('expires')).toBe('2030-01-01T00:00:00Z')
  expect(request.mock.calls[4]![1].body.get('expires')).toBe('2030-01-01T00:00:00Z')
  expect(request.mock.calls[2]![1].headers['Idempotency-Key']).toBeTruthy()
  expect(request.mock.calls[2]![1].headers['Idempotency-Key']).toBe(request.mock.calls[4]![1].headers['Idempotency-Key'])
})

it('refreshes a rejected expiry and preserves the creation draft through rotation', async () => {
  request
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
    .mockResolvedValueOnce(Response.json({ expires: '2030-01-01T00:00:00Z' }))
    .mockResolvedValueOnce(Response.json({ error: 'Expiry rejected' }, { status: 400 }))
    .mockResolvedValueOnce(Response.json({ expires: '2030-01-02T00:00:00Z' }))
    .mockResolvedValueOnce(Response.json({ ...item, id: 2, token: 'replacement' }, { status: 201 }))
    .mockResolvedValueOnce(Response.json({ tokens: [item] }))
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  show()
  await screen.findByText('Rotate')
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Draft' } })
  fireEvent.click(screen.getByText('Rotate'))
  await screen.findByText('Expiry rejected')
  fireEvent.click(screen.getByText('Rotate'))
  await screen.findByText('replacement')
  expect(request.mock.calls[4]![1].body.get('expires')).toBe('2030-01-02T00:00:00Z')
  expect(screen.getByLabelText('Name')).toHaveValue('Draft')
})

it('displays the description literally and sends it on creation', async () => {
  const description = '<b>Radar</b>'
  request
    .mockResolvedValueOnce(Response.json({ tokens: [] }))
    .mockResolvedValueOnce(Response.json({ ...item, description, token: 'secret-value' }))
    .mockResolvedValueOnce(Response.json({ tokens: [{ ...item, description }] }))
  show()
  await screen.findByText('No tokens issued.')
  fireEvent.change(screen.getByLabelText('Description (optional)'), { target: { value: description } })
  await fill()
  expect(await screen.findByText(description)).toBeVisible()
  expect(request.mock.calls[1]![1].body.get('description')).toBe(description)
})
