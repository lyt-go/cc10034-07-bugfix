<template>
  <section class="page" data-module="deploy_policy">
    <header class="page-head">
      <div>
        <h2>策略下发</h2>
        <p class="page-desc">
          服务端核对节点与标签归属：预览生成节点覆盖单，确认时重新核对；已启用标签只以节点启用结果为准。
        </p>
      </div>
    </header>

    <form class="analysis-form" @submit.prevent="loadCoverage()">
      <label>
        目标节点
        <input v-model="node" data-testid="deploy-node" placeholder="如 east / west" required />
      </label>
      <button class="btn primary" data-testid="load-coverage" type="submit">读取节点覆盖单</button>
      <button class="btn ghost" type="button" data-testid="reset-node" @click="resetNode">重置</button>
    </form>

    <p v-if="errorMessage" class="error-text" data-testid="deploy-error">{{ errorMessage }}</p>
    <p v-if="noticeMessage" class="notice-text" data-testid="deploy-notice">{{ noticeMessage }}</p>

    <template v-if="coverage">
      <!-- 节点覆盖单：这次实际能下发/已启用的标签 -->
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">节点 {{ coverage.node }} 名下标签</span>
          <strong class="stat-value">{{ coverage.owned_count }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">实际已启用</span>
          <strong class="stat-value">{{ coverage.enabled_count }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">当前可下发</span>
          <strong class="stat-value">{{ coverage.deployable_labels.length }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">复核队列</span>
          <strong class="stat-value">{{ coverage.pending.length }}</strong>
        </article>
      </div>

      <div class="deploy-grid">
        <article class="analysis-card">
          <h3>节点名下标签（归属本节点）</h3>
          <table class="data-table">
            <thead>
              <tr><th>标签名称</th><th>版本</th><th>标签状态</th></tr>
            </thead>
            <tbody>
              <tr v-for="tag in coverage.owned_tags" :key="`${tag.label}-${tag.version}`">
                <td>{{ tag.label }}</td>
                <td>{{ tag.version }}</td>
                <td>{{ tag.status }}</td>
              </tr>
              <tr v-if="!coverage.owned_tags.length">
                <td colspan="3" class="empty-state">该节点名下暂无标签</td>
              </tr>
            </tbody>
          </table>
        </article>

        <article class="analysis-card">
          <h3>节点启用结果（已启用标签唯一核对来源）</h3>
          <table class="data-table">
            <thead>
              <tr><th>标签</th><th>版本</th><th>启用时间</th><th>来源回执</th></tr>
            </thead>
            <tbody>
              <tr v-for="record in coverage.enabled" :key="`${record.label}-${record.receipt_id}`">
                <td>{{ record.label }}</td>
                <td>{{ record.version }}</td>
                <td>{{ record.enabled_at }}</td>
                <td>{{ record.receipt_id }}</td>
              </tr>
              <tr v-if="!coverage.enabled.length">
                <td colspan="4" class="empty-state">尚无启用结果</td>
              </tr>
            </tbody>
          </table>
        </article>
      </div>

      <!-- 下发入口：同一请求可勾选多项互不依赖的标签 -->
      <article class="analysis-card deploy-panel">
        <h3>节点下发入口</h3>
        <p class="page-desc">
          可下发标签（来自覆盖单）：
          <strong>{{ coverage.deployable_labels.join('、') || '无' }}</strong>
        </p>
        <div class="tag-picker">
          <label v-for="label in coverage.deployable_labels" :key="label" class="tag-option">
            <input
              type="checkbox"
              :value="label"
              :data-testid="`pick-${label}`"
              v-model="selectedLabels"
            />
            {{ label }}
          </label>
          <span v-if="!coverage.deployable_labels.length" class="page-desc">
            名下标签均已启用，没有可下发项
          </span>
        </div>
        <div class="page-actions">
          <button
            class="btn"
            type="button"
            data-testid="preview-deploy"
            :disabled="busy || !selectedLabels.length"
            @click="onPreview"
          >
            预览下发
          </button>
          <button
            class="btn primary"
            type="button"
            data-testid="confirm-deploy"
            :disabled="busy || !currentPreview || currentPreview.confirmed"
            @click="onConfirm"
          >
            确认下发
          </button>
        </div>
      </article>

      <!-- 预览单：服务端归属核对结果 -->
      <article v-if="currentPreview" class="analysis-card deploy-panel" data-testid="preview-sheet">
        <h3>预览单 {{ currentPreview.preview_id }}</h3>
        <p class="page-desc">
          核对编号 {{ currentPreview.check.check_id }} ｜ 核对时间 {{ currentPreview.check.checked_at }}
          ｜ 结果：
          <strong :class="currentPreview.check.all_matched ? 'trend-up' : 'error-text'">
            {{ currentPreview.check.all_matched ? '归属全部一致' : '存在归属冲突' }}
          </strong>
          ｜ {{ currentPreview.confirmed ? '已确认' : '待确认' }}
        </p>
        <table class="data-table">
          <thead>
            <tr><th>请求标签</th><th>归属核对</th><th>当前归属节点</th><th>版本</th></tr>
          </thead>
          <tbody>
            <tr v-for="item in currentPreview.check.items" :key="item.label">
              <td>{{ item.label }}</td>
              <td :class="item.owned_by_node ? 'trend-up' : 'error-text'">{{ item.status }}</td>
              <td>{{ item.owner_node ?? '—' }}</td>
              <td>{{ item.version || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </article>

      <!-- 复核队列：迁走项与未迁移项的后续处理 -->
      <article class="analysis-card deploy-panel">
        <h3>复核队列（归属变更与下发确认冲突后的追踪）</h3>
        <table class="data-table">
          <thead>
            <tr><th>标签</th><th>追踪状态</th><th>说明</th><th>来源核对</th><th>可处理动作</th></tr>
          </thead>
          <tbody>
            <tr v-for="item in coverage.pending" :key="item.key" :data-testid="`pending-${item.key}`">
              <td>{{ item.label }}</td>
              <td :class="item.status === '已迁移' ? 'error-text' : ''">{{ item.status }}</td>
              <td>{{ item.detail }}</td>
              <td>{{ item.check_id }}</td>
              <td class="row-actions">
                <template v-if="item.status !== '已迁移'">
                  <button
                    class="link"
                    type="button"
                    :data-testid="`effect-${item.key}`"
                    :disabled="busy"
                    @click="onResolve(item.key, '立即生效')"
                  >
                    立即生效
                  </button>
                  <button
                    class="link"
                    type="button"
                    :data-testid="`review-${item.key}`"
                    :disabled="busy"
                    @click="onResolve(item.key, '回到复核')"
                  >
                    回到复核
                  </button>
                </template>
                <span v-else class="page-desc">已迁走，终止处理</span>
              </td>
            </tr>
            <tr v-if="!coverage.pending.length">
              <td colspan="5" class="empty-state">复核队列为空</td>
            </tr>
          </tbody>
        </table>
      </article>

      <!-- 归属变更入口：模拟预览后标签被迁到其他节点 -->
      <article class="analysis-card deploy-panel">
        <h3>标签归属变更</h3>
        <form class="analysis-form" @submit.prevent="onTransfer">
          <label>
            标签名称
            <input v-model="transferForm.label" data-testid="transfer-label" placeholder="如 sample" required />
          </label>
          <label>
            源节点
            <input v-model="transferForm.fromNode" data-testid="transfer-from" :placeholder="coverage.node" required />
          </label>
          <label>
            目标节点
            <input v-model="transferForm.targetNode" data-testid="transfer-to" placeholder="如 west" required />
          </label>
          <button class="btn" type="submit" data-testid="transfer-submit" :disabled="busy">
            执行迁移
          </button>
        </form>
      </article>

      <!-- 下发回执：一份回执只绑定一次归属核对 -->
      <article class="analysis-card deploy-panel">
        <h3>下发回执（每份回执对应一次归属核对）</h3>
        <table class="data-table">
          <thead>
            <tr><th>回执编号</th><th>核对编号</th><th>节点</th><th>标签</th><th>结果</th><th>时间</th></tr>
          </thead>
          <tbody>
            <tr v-for="receipt in receipts" :key="receipt.receipt_id" :data-testid="`receipt-${receipt.receipt_id}`">
              <td>{{ receipt.receipt_id }}</td>
              <td>{{ receipt.check_id }}</td>
              <td>{{ receipt.node }}</td>
              <td>{{ receipt.labels.join('、') }}</td>
              <td :class="receipt.result === '通过' ? 'trend-up' : 'error-text'">{{ receipt.result }}</td>
              <td>{{ receipt.created_at }}</td>
            </tr>
            <tr v-if="!receipts.length">
              <td colspan="6" class="empty-state">暂无回执</td>
            </tr>
          </tbody>
        </table>
      </article>

      <!-- 策略清单页面：目标节点精确筛选，与下发入口共用同一份服务端核对 -->
      <article class="analysis-card deploy-panel">
        <h3>策略清单（按目标节点精确筛选，不含其他节点资源）</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>分发编号</th><th>策略内容</th><th>目标节点</th><th>下发状态</th><th>当前状态</th><th>操作时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in policyRows" :key="String(row.id)" :data-testid="`policy-row-${row.id}`">
              <td>{{ row['分发编号'] }}</td>
              <td>{{ row['策略内容'] }}</td>
              <td>{{ row['目标节点'] }}</td>
              <td>{{ row['下发状态'] }}</td>
              <td>{{ row.status }}</td>
              <td>{{ row['操作时间'] }}</td>
            </tr>
            <tr v-if="!policyRows.length">
              <td colspan="6" class="empty-state">节点 {{ coverage.node }} 名下暂无策略清单</td>
            </tr>
          </tbody>
        </table>
      </article>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  confirmDeploy,
  fetchCoverage,
  fetchReceipts,
  previewDeploy,
  resolvePending,
  transferTag,
  type DeployResponse,
  type NodeCoverage,
  type Preview,
  type Receipt,
} from '@/api/deploy'
import type { EntryRow } from '@/data/types'

const node = ref('east')
const coverage = ref<NodeCoverage | null>(null)
const policyRows = ref<EntryRow[]>([])
const selectedLabels = ref<string[]>([])
const currentPreview = ref<Preview | null>(null)
const receipts = ref<Receipt[]>([])
const errorMessage = ref('')
const noticeMessage = ref('')
const busy = ref(false)
const transferForm = ref({ label: 'sample', fromNode: 'east', targetNode: 'west' })

function resetNode() {
  node.value = ''
  coverage.value = null
  policyRows.value = []
  currentPreview.value = null
  selectedLabels.value = []
  errorMessage.value = ''
  noticeMessage.value = ''
}

async function loadCoverage(keepPreview = false) {
  if (!node.value.trim()) {
    errorMessage.value = '请先输入目标节点'
    return
  }
  errorMessage.value = ''
  try {
    const targetNode = node.value.trim()
    coverage.value = await fetchCoverage(targetNode)
    // 清单页面与节点下发入口使用同一套后端筛选（目标节点精确匹配）。
    const page = await listEntries('deploy_policy', { 目标节点: targetNode })
    policyRows.value = page.items
    // 归属变更后仍要确认“原预览单”，因此迁移刷新时保留预览与勾选状态。
    if (!keepPreview) {
      selectedLabels.value = []
      currentPreview.value = null
    }
    await loadReceipts()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '节点覆盖单读取失败'
  }
}

async function loadReceipts() {
  try {
    const payload = await fetchReceipts()
    receipts.value = payload.items
  } catch {
    receipts.value = []
  }
}

function applyResponse(result: DeployResponse) {
  noticeMessage.value = result.message
  if (!result.ok) errorMessage.value = result.message
  else errorMessage.value = ''
  if (result.coverage) coverage.value = result.coverage
  if (result.preview) currentPreview.value = result.preview
}

async function onPreview() {
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await previewDeploy(node.value.trim(), selectedLabels.value)
    applyResponse(result)
    if (result.ok && result.coverage) coverage.value = result.coverage
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '预览失败'
  } finally {
    busy.value = false
  }
}

async function onConfirm() {
  if (!currentPreview.value) return
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await confirmDeploy(currentPreview.value.preview_id)
    applyResponse(result)
    // 服务端已把预览单置为已确认，客户端同步状态并禁用确认按钮（不能重复下发）。
    if (currentPreview.value) {
      currentPreview.value = { ...currentPreview.value, confirmed: true }
    }
    await loadReceipts()
    // 刷新完整覆盖单（含复核队列与启用结果），同时保留已确认的预览单展示。
    await loadCoverage(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '确认下发失败'
  } finally {
    busy.value = false
  }
}

async function onResolve(key: string, action: string) {
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await resolvePending(key, action)
    applyResponse(result)
    await loadReceipts()
    // 复核动作会改变追踪状态和节点启用结果，刷新覆盖单（不涉及预览单）。
    await loadCoverage(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复核处理失败'
  } finally {
    busy.value = false
  }
}

async function onTransfer() {
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await transferTag(
      transferForm.value.label.trim(),
      transferForm.value.fromNode.trim(),
      transferForm.value.targetNode.trim(),
    )
    applyResponse(result)
    // 保留原预览单，使「预览 → 迁移 → 确认原清单」的链路可以继续。
    await loadCoverage(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '归属变更失败'
  } finally {
    busy.value = false
  }
}

onMounted(loadCoverage)
</script>

<style scoped>
.deploy-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-bottom: 12px;
}
.deploy-panel {
  margin-bottom: 12px;
}
.tag-picker {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin: 8px 0;
}
.tag-option {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
}
.notice-text {
  color: #1d4ed8;
}
@media (max-width: 960px) {
  .deploy-grid {
    grid-template-columns: 1fr;
  }
}
</style>
