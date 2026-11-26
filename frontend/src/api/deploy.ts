/** 策略下发链路 API：节点覆盖单、归属核对、预览/确认、复核处理、归属变更。 */
import { fetchJson, request } from './client'

export type OwnedTag = {
  label: string
  version: string
  status: string
}

export type EnabledRecord = {
  label: string
  version: string
  enabled_at: string
  check_id: string
  receipt_id: string
}

export type PendingItem = {
  key: string
  node: string
  label: string
  status: string
  detail: string
  check_id: string
  receipt_id: string
  preview_id: string | null
  updated_at: string
}

export type NodeCoverage = {
  node: string
  owned_tags: OwnedTag[]
  enabled: EnabledRecord[]
  deployable_labels: string[]
  pending: PendingItem[]
  enabled_count: number
  owned_count: number
}

export type CheckItem = {
  label: string
  owned_by_node: boolean
  status: string
  owner_node: string | null
  version: string
}

export type OwnershipCheck = {
  check_id: string
  checked_at: string
  node: string
  items: CheckItem[]
  matched_labels: string[]
  conflict_labels: string[]
  all_matched: boolean
}

export type Receipt = {
  receipt_id: string
  check_id: string
  preview_id: string | null
  node: string
  labels: string[]
  result: string
  items: CheckItem[]
  migrated: { label: string; owner_node: string | null; pending_key: string }[]
  enabled: EnabledRecord[]
  created_at: string
}

export type Preview = {
  preview_id: string
  created_at: string
  node: string
  labels: string[]
  check: OwnershipCheck
  coverage: NodeCoverage
  confirmed: boolean
}

export type DeployResponse = {
  ok: boolean
  message: string
  preview?: Preview
  receipt?: Receipt
  enabled?: EnabledRecord[]
  pending?: PendingItem[]
  coverage?: NodeCoverage
  tag?: Record<string, string | number | boolean>
}

async function post(path: string, payload: Record<string, unknown>): Promise<DeployResponse> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return (await response.json()) as DeployResponse
}

export function fetchTags(node?: string): Promise<{ items: Record<string, unknown>[]; total: number }> {
  const query = node ? `?node=${encodeURIComponent(node)}` : ''
  return fetchJson(`/api/deploy/tags${query}`)
}

export function fetchCoverage(node: string): Promise<NodeCoverage> {
  return fetchJson(`/api/deploy/coverage?node=${encodeURIComponent(node)}`)
}

export function previewDeploy(node: string, labels: string[]): Promise<DeployResponse> {
  return post('/api/deploy/preview', { node, labels })
}

export function confirmDeploy(previewId: string): Promise<DeployResponse> {
  return post('/api/deploy/confirm', { preview_id: previewId })
}

export function resolvePending(key: string, action: string): Promise<DeployResponse> {
  return post('/api/deploy/pending/resolve', { key, action })
}

export function transferTag(label: string, fromNode: string, targetNode: string): Promise<DeployResponse> {
  return post('/api/deploy/transfer', {
    label,
    from_node: fromNode,
    target_node: targetNode,
  })
}

export function fetchReceipts(): Promise<{ items: Receipt[]; total: number }> {
  return fetchJson('/api/deploy/receipts')
}

export function fetchPending(node?: string): Promise<{ items: PendingItem[]; total: number }> {
  const query = node ? `?node=${encodeURIComponent(node)}` : ''
  return fetchJson(`/api/deploy/pending${query}`)
}
