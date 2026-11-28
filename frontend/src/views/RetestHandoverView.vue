<template>
  <section class="page">
    <header class="page-head">
      <div>
        <h2>复验换班交接</h2>
        <p class="page-desc">
          复验留样换班时，只有指定受托人可凭代领签认单领取限定工程与用途的留样；
          送检回执必须关联有效签认。试验员开始试验时用本轮回执核对实际送样经办人和授权范围。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="refresh-workflow" type="button" @click="load">
          刷新手续台账
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">签认单总数</span>
        <strong class="stat-value">{{ signoffs.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">生效领用</span>
        <strong class="stat-value">{{ effectiveCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">在途回执</span>
        <strong class="stat-value">{{ inFlightCount }}</strong>
      </article>
    </div>

    <form class="filter-bar" @submit.prevent="load">
      <label class="filter-item">
        <span>样品编号</span>
        <input v-model="sampleNo" data-testid="workflow-sample" placeholder="按样品编号检索，如 FY-A1-01" />
      </label>
      <button class="btn" data-testid="workflow-query" type="submit">查询</button>
    </form>

    <h3 class="section-title">代领签认单</h3>
    <table class="data-table">
      <thead>
        <tr>
          <th>签认单编号</th><th>工程编号</th><th>样品编号</th><th>用途</th>
          <th>指定受托人</th><th>实际受托人</th><th>授权班组</th>
          <th>授权范围</th><th>状态</th><th>办理</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in signoffs" :key="row.id" :data-testid="`signoff-${row.签认单编号}`">
          <td>{{ row.签认单编号 }}</td>
          <td>{{ row.工程编号 }}</td>
          <td>{{ row.样品编号 }}</td>
          <td>{{ row.用途 }}</td>
          <td>{{ row.指定受托人 }}</td>
          <td>{{ row.实际受托人 || '—' }}</td>
          <td>{{ row.授权班组 }}</td>
          <td class="scope-cell">{{ row.授权范围 }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in signoffActions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`signoff-${row.签认单编号}-${action}`"
              @click="runSignoffAction(row, action)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!signoffs.length">
          <td colspan="10" class="empty-state">暂无代领签认单</td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">土样送检回执</h3>
    <table class="data-table">
      <thead>
        <tr>
          <th>送检回执编号</th><th>样品编号</th><th>用途</th><th>签认单编号</th>
          <th>实际送样经办人</th><th>送检班组</th><th>授权范围</th>
          <th>状态</th><th>核对结果</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in submissions" :key="row.id" :data-testid="`receipt-${row.送检回执编号}`">
          <td>{{ row.送检回执编号 }}</td>
          <td>{{ row.样品编号 }}</td>
          <td>{{ row.用途 }}</td>
          <td>{{ row.签认单编号 }}</td>
          <td>{{ row.实际送样经办人 }}</td>
          <td>{{ row.送检班组 }}</td>
          <td class="scope-cell">{{ row.授权范围 }}</td>
          <td>{{ row.status }}</td>
          <td>{{ row.核对结果 || '—' }}</td>
        </tr>
        <tr v-if="!submissions.length">
          <td colspan="9" class="empty-state">暂无送检回执</td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">已完成复验的授权留痕</h3>
    <table class="data-table">
      <thead>
        <tr>
          <th>试验编号</th><th>样品编号</th><th>代领签认单编号</th>
          <th>实际受托人</th><th>授权范围</th><th>送检回执编号</th><th>状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in completedRetests" :key="row.试验编号" :data-testid="`completed-${row.试验编号}`">
          <td>{{ row.试验编号 }}</td>
          <td>{{ row.样品编号 }}</td>
          <td>{{ row.代领签认单编号 }}</td>
          <td>{{ row.实际受托人 }}</td>
          <td class="scope-cell">{{ row.授权范围 }}</td>
          <td>{{ row.送检回执编号 }}</td>
          <td>{{ row.status }}</td>
        </tr>
        <tr v-if="!completedRetests.length">
          <td colspan="7" class="empty-state">暂无已完成复验记录</td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">开始试验用样核验</h3>
    <form class="verify-form" @submit.prevent="verifyStart">
      <label class="filter-item">
        <span>试验记录 id</span>
        <input v-model="startForm.testId" data-testid="verify-test-id" required />
      </label>
      <label class="filter-item">
        <span>送检回执编号</span>
        <input v-model="startForm.receiptNo" data-testid="verify-receipt" placeholder="SJ-20261128-002" required />
      </label>
      <button class="btn primary" data-testid="verify-start" type="submit" :disabled="verifying">
        {{ verifying ? '核验中…' : '开始试验并核验' }}
      </button>
    </form>

    <div v-if="verification" class="verify-result" data-testid="verify-result">
      <p>
        <strong>批准结果：</strong>{{ verification.批准结果 }}
        <span v-if="verification.采用班组">｜需要采用的班组：{{ verification.采用班组 }}</span>
      </p>
      <p><strong>原因：</strong>{{ verification.原因 }}</p>
      <p><strong>实际送样经办人：</strong>{{ verification.实际送样经办人 || '—' }}</p>
      <p><strong>实际受托人：</strong>{{ verification.实际受托人 || '—' }}</p>
      <p><strong>授权范围：</strong>{{ verification.授权范围 || '—' }}</p>
      <p v-if="verification.建议送检回执编号">
        <strong>建议改用回执：</strong>{{ verification.建议送检回执编号 }}
        （经办人 {{ verification.建议实际送样经办人 }}，班组 {{ verification.可采用班组 }}）
      </p>
    </div>

    <footer class="page-foot">
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { fetchJson, request } from '@/api/client'
import { runAction } from '@/api/backend-service'

type SignoffRow = {
  id: number
  status: string
  [field: string]: string | number | boolean
}

type SubmissionRow = SignoffRow

type CompletedRetest = {
  试验编号: string
  样品编号: string
  代领签认单编号: string
  实际受托人: string
  授权范围: string
  送检回执编号: string
  status: string
}

type Worksheet = {
  sample_no: string
  signoffs: SignoffRow[]
  submissions: SubmissionRow[]
  completed_retests: CompletedRetest[]
  effective_signoff_count: number
}

const signoffs = ref<SignoffRow[]>([])
const submissions = ref<SubmissionRow[]>([])
const completedRetests = ref<CompletedRetest[]>([])
const effectiveCount = ref(0)
const inFlightCount = computed(
  () => submissions.value.filter((row) => row.status === '在途').length,
)
const sampleNo = ref('')
const errorMessage = ref('')
const signoffActions = ['接单领用', '撤销授权']
const verifying = ref(false)
const verification = ref<Record<string, string | boolean> | null>(null)
const startForm = ref({ testId: '6', receiptNo: '' })

async function load() {
  errorMessage.value = ''
  try {
    const query = sampleNo.value ? `?sample_no=${encodeURIComponent(sampleNo.value)}` : ''
    const payload = await fetchJson<Worksheet>(`/api/pickup-flow/worksheet${query}`)
    signoffs.value = payload.signoffs
    submissions.value = payload.submissions
    completedRetests.value = payload.completed_retests
    effectiveCount.value = payload.effective_signoff_count
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '手续台账读取失败'
  }
}

async function runSignoffAction(row: SignoffRow, action: string) {
  errorMessage.value = ''
  const operator = window.prompt(
    action === '接单领用' ? '请输入接单人（须为指定受托人）' : '请输入撤销操作人',
    action === '接单领用' ? String(row.指定受托人) : '',
  )
  if (!operator) return
  try {
    const result = await runAction('pickup_authorization', Number(row.id), action, { operator })
    if (!result.ok) throw new Error(result.message)
    await load()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '签认办理失败'
  }
}

async function verifyStart() {
  verifying.value = true
  errorMessage.value = ''
  verification.value = null
  try {
    const response = await request(
      `/api/lab_test/${startForm.value.testId}/actions`,
      {
        method: 'POST',
        body: JSON.stringify({
          action: '开始试验',
          values: { 送检回执编号: startForm.value.receiptNo },
        }),
      },
    )
    const payload = await response.json()
    verification.value = payload.verification ?? {
      批准结果: payload.ok ? '批准' : '不批准',
      原因: payload.message,
    }
    await load()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '开验核验失败'
  } finally {
    verifying.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.section-title { margin: 24px 0 8px; font-size: 1rem; }
.verify-form {
  display: flex;
  gap: 12px;
  align-items: flex-end;
  flex-wrap: wrap;
  padding: 12px 0;
}
.scope-cell { font-size: 0.82rem; color: var(--color-muted); }
.verify-result {
  margin-top: 16px;
  padding: 12px 16px;
  border: 1px solid var(--color-border);
  border-radius: 8px;
  background: var(--color-surface);
}
.verify-result p { margin: 4px 0; }
</style>
