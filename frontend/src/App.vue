<script setup>
import { computed, ref, onMounted } from 'vue'
import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'

const redditUrl = ref('')
const loading = ref(false)
const reviewing = ref(false)
const review = ref(null)
const progress = ref('')
const md = new MarkdownIt({ html: false, linkify: false })
md.renderer.rules.image = () => ''
const renderedNotes = computed(() => {
  const notes = (review.value?.notes || '').replace(/\[([a-z0-9]+)\](?!\()/g, (token, id) => {
    const link = review.value?.links?.[id]
    return link ? `[${id}](${link})` : token
  })
  return DOMPurify.sanitize(md.render(notes))
})
async function copyReview() {
  try {
    const notes = review.value.notes.replace(/\[([a-z0-9]+)\](?!\()/g, (token, id) =>
      review.value.links?.[id] ? `[${id}](${review.value.links[id]})` : token)
    await navigator.clipboard.writeText(notes)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1600)
  } catch { error.value = 'Clipboard unavailable. Select and copy the notes manually.' }
}
async function pollJob(id) {
  sessionStorage.setItem('reviewJob', id)
  for (;;) {
    const response = await fetch(`${API_URL}/api/review/${id}`, { credentials: 'include' })
    const job = await response.json()
    if (!response.ok) {
      if (response.status === 404) sessionStorage.removeItem('reviewJob')
      throw new Error(job.detail || 'Could not check review progress.')
    }
    progress.value = job.stage + (job.eligible ? ` · ${job.analyzed || 0}/${job.eligible} comments analyzed` : '')
    if (job.partial_result) review.value = job.partial_result
    if (job.status === 'completed') {
      review.value = job.result
      sessionStorage.removeItem('reviewJob')
      return
    }
    if (job.status === 'failed') {
      sessionStorage.removeItem('reviewJob')
      throw new Error(job.error)
    }
    await new Promise(resolve => setTimeout(resolve, 1500))
  }
}
onMounted(async () => {
  const id = sessionStorage.getItem('reviewJob')
  if (!id) return
  loading.value = true
  reviewing.value = true
  try { await pollJob(id) }
  catch (err) { error.value = err.message }
  finally { loading.value = false }
})
const error = ref('')
const result = ref(null)
const copied = ref(false)

const API_URL = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '')
const canGenerate = computed(() => redditUrl.value.trim().length > 0 && !loading.value)

async function generateMarkdown() {
  return generate(false)
}

async function generate(ai) {
  if (!canGenerate.value) return
  reviewing.value = ai
  error.value = ''
  copied.value = false
  loading.value = true
  progress.value = ai ? 'Starting research…' : 'Generating Markdown…'

  try {
    const response = await fetch(`${API_URL}/api/${ai ? 'review' : 'recap'}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ url: redditUrl.value.trim() }),
    })
    const data = await response.json().catch(() => ({}))
    if (!response.ok) {
      throw new Error(data.detail || 'Could not complete request.')
    }
    if (ai) await pollJob(data.id)
    else result.value = data
  } catch (err) {
    error.value = err.message || 'Could not complete request.'
  } finally {
    loading.value = false
  }
}

async function copyMarkdown() {
  if (!result.value?.markdown) return
  try {
    await navigator.clipboard.writeText(result.value.markdown)
  } catch {
    error.value = 'Clipboard unavailable. Select and copy the Markdown manually.'
    return
  }
  copied.value = true
  window.setTimeout(() => {
    copied.value = false
  }, 1600)
}

function safeFilename() {
  if (result.value?.filename) return result.value.filename
  const title = result.value?.title || 'reddit-recap'
  const slug = title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 80)
  return `${slug || 'reddit-recap'}.md`
}

function downloadMarkdown() {
  if (!result.value?.markdown) return
  const blob = new Blob([result.value.markdown], { type: 'text/markdown;charset=utf-8' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = safeFilename()
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(link.href)
}
</script>

<template>
  <main class="page-shell">
    <section class="workspace">
      <header class="masthead">
        <div>
          <p class="eyebrow">Private utility</p>
          <h1>Reddit Match Thread Recap</h1>
          <p class="lede">Paste a match thread to find clip leads or export a quick recap.</p>
        </div>
      </header>

      <form class="generator" @submit.prevent="generateMarkdown">
        <label for="reddit-url">Reddit thread URL</label>
        <div class="input-row">
          <input
            id="reddit-url"
            v-model="redditUrl" :disabled="loading"
            type="url"
            placeholder="https://www.reddit.com/r/DotA2/comments/..."
            autocomplete="off"
          />
          <button type="submit" :disabled="!canGenerate">
            {{ loading && !reviewing ? 'Generating...' : 'Generate Markdown' }}
          </button>
        </div>
        <div class="review-action">
          <button type="button" :disabled="!canGenerate" @click="generate(true)">
            {{ loading && reviewing ? 'Reading thread…' : 'Find clip leads' }}
          </button>
          <small>Uses the paid OpenAI API. Sends the title and comments with numbered authors.</small>
        </div>
        <p v-if="loading" role="status" class="progress">{{ progress }}</p>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
      </form>

      <section v-if="review" class="result" aria-live="polite">
        <div class="result-header">
          <p class="eyebrow">Clip research · {{ review.count }} / {{ review.eligible }} eligible comments sent for analysis</p>
          <button type="button" class="secondary" @click="copyReview">{{ copied ? 'Copied' : 'Copy research' }}</button>
        </div>
        <p>{{ review.retrieved }} retrieved · {{ review.excluded }} excluded (bots/deleted/empty) · {{ review.total }} reported by Reddit</p>
        <p v-if="review.usage">{{ review.model }} · {{ review.usage.input_tokens.toLocaleString() }} input / {{ review.usage.output_tokens.toLocaleString() }} output tokens<span v-if="review.estimated_cost_usd != null"> · estimated ${{ review.estimated_cost_usd.toFixed(3) }}</span></p>
        <h2>{{ review.title }}</h2>
        <p v-if="review.partial">Coverage gap: Reddit reported more comments than could be retrieved, or left unexpanded replies. Counts can include removed comments.</p>
        <p v-if="review.clipped">Long comments were shortened.</p>
        <p v-if="review.incomplete && !loading" role="alert">The review ended early. Notes may be incomplete.</p>
        <p v-else-if="review.incomplete">Research is still running. Completed windows appear below.</p>
        <div class="notes" v-html="renderedNotes"></div>
      </section>

      <section v-if="result" class="result" aria-live="polite">
        <div class="result-header">
          <div>
            <p class="eyebrow">Generated recap</p>
            <h2>{{ result.title }}</h2>
          </div>
          <div class="actions">
            <button type="button" class="secondary" @click="copyMarkdown">
              {{ copied ? 'Copied' : 'Copy Markdown' }}
            </button>
            <button type="button" class="secondary" @click="downloadMarkdown">
              Download .md
            </button>
          </div>
        </div>

        <dl class="meta-grid">
          <div>
            <dt>Subreddit</dt>
            <dd>r/{{ result.subreddit }}</dd>
          </div>
          <div>
            <dt>Comments processed</dt>
            <dd>{{ result.comment_count }}</dd>
          </div>
          <div class="url-meta">
            <dt>Original URL</dt>
            <dd><a :href="result.url" target="_blank" rel="noreferrer">{{ result.url }}</a></dd>
          </div>
        </dl>

        <textarea
          class="markdown-preview"
          readonly
          :value="result.markdown"
          aria-label="Generated markdown preview"
        />
      </section>
    </section>
  </main>
</template>

<style scoped>
.review-action { display: flex; align-items: center; gap: 1rem; flex-wrap: wrap; margin-top: 1rem; }
.notes { overflow-wrap: anywhere; line-height: 1.65; }
.notes a { color: inherit; text-decoration: underline; }
.notes :deep(h2) { margin-top: 1.5rem; font-size: 24px; }
.notes :deep(h3) { margin-top: 1.4rem; padding-top: 1rem; border-top: 1px solid #ccc; font-size: 20px; }
.notes :deep(li) { margin: .5rem 0; }
.notes :deep(blockquote) { border-left: 3px solid #135f63; margin-left: 0; padding-left: 1rem; }
.progress { padding: 1rem; background: #e5eee7; border-radius: 6px; }
</style>
