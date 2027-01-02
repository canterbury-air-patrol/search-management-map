import type L from 'leaflet'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { SearchAdderDialog } from './SearchAdderDialog'

vi.mock('../cookies', () => ({ cookieJar: { get: () => 'csrf' } }))

const fetchMock = vi.fn<typeof fetch>()

afterEach(() => {
  vi.unstubAllGlobals()
  fetchMock.mockReset()
})

async function openDialog(objectType: 'point' | 'line' = 'point') {
  vi.stubGlobal('fetch', fetchMock)
  fetchMock.mockResolvedValueOnce(Response.json({ asset_types: [{ id: 7, name: 'Boat' }] }))
  const onClose = vi.fn()
  const dialog = render(<SearchAdderDialog map={{} as L.Map} objectType={objectType} objectID={42} onClose={onClose} />)
  await screen.findByRole('option', { name: 'Boat' })
  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '200' } })
  return { ...dialog, onClose }
}

function createdSearch() {
  return Response.json({ type: 'FeatureCollection', features: [{ type: 'Feature', id: 15, geometry: null, properties: {} }] })
}

function create() {
  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
}

function postKeys() {
  return fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST').map(([, init]) => new Headers(init?.headers).get('Idempotency-Key'))
}

describe('SearchAdderDialog', () => {
  it('locks the form until the POST succeeds and sends both CSRF and retry headers', async () => {
    const { onClose } = await openDialog()
    let finish!: (response: Response) => void
    fetchMock.mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        finish = resolve
      })
    )
    create()
    const pending = screen.getByRole('button', { name: 'Creating…' })
    expect(pending).toBeDisabled()
    expect(screen.getByRole('spinbutton')).toBeDisabled()
    fireEvent.click(pending)
    expect(onClose).not.toHaveBeenCalled()
    expect(postKeys()).toEqual([expect.any(String)])
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/search/sector/create/',
      expect.objectContaining({
        headers: expect.objectContaining({ 'X-CSRFToken': 'csrf', 'Idempotency-Key': expect.any(String) })
      })
    )
    finish(createdSearch())
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })

  it('reuses a key after a lost response but starts fresh when the dialog reopens', async () => {
    const { onClose, unmount } = await openDialog()
    fetchMock.mockRejectedValueOnce(new Error('Timeout')).mockResolvedValueOnce(createdSearch())
    create()
    expect(await screen.findByRole('alert')).toHaveTextContent('Retry')
    expect(onClose).not.toHaveBeenCalled()
    create()
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
    unmount()
    await openDialog()
    fetchMock.mockResolvedValueOnce(createdSearch())
    create()
    const [original, retry, next] = postKeys()
    expect(original).toBeTruthy()
    expect(retry).toBe(original)
    expect(next).toBeTruthy()
    expect(next).not.toBe(original)
  })

  it.each(['<html>Login</html>', '{"type":"FeatureCollection","features":[]}'])('keeps the key after an unexpected 200 response: %s', async (body) => {
    const { onClose } = await openDialog()
    fetchMock.mockResolvedValueOnce(new Response(body)).mockResolvedValueOnce(createdSearch())
    create()
    await screen.findByRole('alert')
    expect(onClose).not.toHaveBeenCalled()
    create()
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
    expect(postKeys()[1]).toBe(postKeys()[0])
  })

  it('reuses a key when the same width is entered with leading zeros', async () => {
    await openDialog()
    fetchMock.mockRejectedValue(new Error('Timeout'))
    create()
    await screen.findByRole('alert')
    fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '0200' } })
    create()
    await screen.findByRole('alert')
    expect(postKeys()[1]).toBe(postKeys()[0])
  })

  it('reuses a key when widths truncate to the same whole meters', async () => {
    await openDialog('line')
    fireEvent.change(screen.getByRole('option', { name: 'Track Line' }).closest('select')!, { target: { value: 'creeping-line' } })
    const [sweepWidth, width] = screen.getAllByRole('spinbutton')
    fetchMock.mockRejectedValue(new Error('Timeout'))
    for (const [sweepValue, widthValue] of [
      ['200.5', '100'],
      ['200.9', '100.9'],
      ['200.9', '101']
    ]) {
      fireEvent.change(sweepWidth!, { target: { value: sweepValue } })
      fireEvent.change(width!, { target: { value: widthValue } })
      create()
      await screen.findByRole('alert')
    }
    const [original, equivalent, changed] = postKeys()
    expect(equivalent).toBe(original)
    expect(changed).not.toBe(original)
  })

  it('matches expanding box width truncation and the default bearing', async () => {
    await openDialog()
    fireEvent.change(screen.getByRole('option', { name: 'Sector' }).closest('select')!, { target: { value: 'expanding-box' } })
    const [width, iterations, bearing] = screen.getAllByRole('spinbutton')
    fireEvent.change(iterations!, { target: { value: '4' } })
    fetchMock.mockRejectedValue(new Error('Timeout'))
    create()
    await screen.findByRole('alert')
    fireEvent.change(width!, { target: { value: '200.5' } })
    fireEvent.change(bearing!, { target: { value: '' } })
    create()
    await screen.findByRole('alert')
    expect(postKeys()[1]).toBe(postKeys()[0])
  })

  it('uses a different key for changed inputs and remembers the original on revert', async () => {
    await openDialog()
    for (const width of ['200', '300', '200']) {
      fireEvent.change(screen.getByRole('spinbutton'), { target: { value: width } })
      fetchMock.mockResolvedValueOnce(new Response('', { status: 503 }))
      create()
      await screen.findByRole('alert')
    }
    const [original, changed, reverted] = postKeys()
    expect(changed).not.toBe(original)
    expect(reverted).toBe(original)
  })

  it('ignores hidden fields when retrying a previous pattern', async () => {
    await openDialog()
    const pattern = screen.getByRole('option', { name: 'Sector' }).closest('select')!
    for (const value of ['sector', 'expanding-box', 'sector']) {
      fireEvent.change(pattern, { target: { value } })
      if (value === 'expanding-box') {
        fireEvent.change(screen.getAllByRole('spinbutton')[1]!, { target: { value: '4' } })
      }
      fetchMock.mockRejectedValueOnce(new Error('Timeout'))
      create()
      await screen.findByRole('alert')
    }
    const [sector, box, retry] = postKeys()
    expect(box).not.toBe(sector)
    expect(retry).toBe(sector)
    expect(fetchMock.mock.calls[2]?.[1]?.body?.toString()).toContain('iterations=4')
    expect(fetchMock.mock.calls[3]?.[1]?.body?.toString()).not.toContain('iterations')
  })
})
