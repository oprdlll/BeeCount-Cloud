import { afterEach, describe, expect, it, vi } from 'vitest'

import { fetchRelatedTransactions, type WorkspaceTransaction } from '@beecount/api-client'

const baseTx: WorkspaceTransaction = {
  id: 'tx-main',
  tx_index: 0,
  tx_type: 'expense',
  amount: 151.32,
  happened_at: '2026-12-29T20:54:00Z',
  note: '主账单',
  category_name: null,
  category_kind: null,
  account_name: null,
  from_account_name: null,
  to_account_name: null,
  tags: null,
  tags_list: [],
  tag_ids: [],
  attachments: null,
  related_group_id: 'order:3317240064142006850',
  last_change_id: 1,
  ledger_id: 'lg1',
  ledger_name: '账本',
  created_by_user_id: null,
  created_by_email: null
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('fetchRelatedTransactions', () => {
  it('requests the related endpoint with ledger_id and normalizes items', async () => {
    const fetchMock = vi.fn(async () => new Response(
      JSON.stringify({
        group_id: 'order:3317240064142006850',
        current: { ...baseTx, created_by_avatar_url: '/api/v1/profile/avatar/u1?v=2' },
        items: [baseTx, { ...baseTx, id: 'tx-fee', amount: 9.08, note: '手续费' }]
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } }
    ))
    vi.stubGlobal('fetch', fetchMock)

    const res = await fetchRelatedTransactions('tok', 'tx-main', { ledgerId: 'lg1', limit: 50 })
    expect(fetchMock).toHaveBeenCalledOnce()
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toContain('/read/workspace/transactions/tx-main/related?ledger_id=lg1&limit=50')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok')
    expect(res.group_id).toBe('order:3317240064142006850')
    expect(res.items.map((i) => i.id)).toEqual(['tx-main', 'tx-fee'])
    expect(res.current.created_by_avatar_url).toBe('/api/v1/profile/avatar/u1?v=2')
  })

  it('returns empty group when transaction has no related_group_id', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(
      JSON.stringify({ group_id: null, current: { ...baseTx, related_group_id: null }, items: [] }),
      { status: 200, headers: { 'Content-Type': 'application/json' } }
    )))
    const res = await fetchRelatedTransactions('tok', 'tx-main')
    expect(res.group_id).toBeNull()
    expect(res.items).toEqual([])
  })
})
