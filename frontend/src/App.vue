<script setup>
import { computed, ref } from 'vue'

const redditUrl = ref('')
const loading = ref(false)
const reviewing = ref(false)
const review = ref(null)
const parts = computed(() => (review.value?.notes || '').split(/(\[[a-z0-9]+\])/g))
function source(token) {
  return review.value?.links?.[token.slice(1, -1)]
}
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
  review.value = null
  error.value = ''
  copied.value = false
  result.value = null
  loading.value = true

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
    if (ai) review.value = data
    else result.value = data
  } catch (err) {
    error.value = err.message || 'Could not complete request.'
  } finally {
    loading.value = false
  }
}

async function copyMarkdown() {
  if (!result.value?.markdown) return
  await navigator.clipboard.writeText(result.value.markdown)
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
        <p v-if="error" class="error" role="alert">{{ error }}</p>
      </form>

      <section v-if="review" class="result" aria-live="polite">
        <p class="eyebrow">Clip research · {{ review.count }} of {{ review.total }} comments</p>
        <h2>{{ review.title }}</h2>
        <p v-if="review.partial">Sampled thread. Some comments were skipped.</p>
        <p v-if="review.clipped">Long comments were shortened.</p>
        <p v-if="review.incomplete" role="alert">The review ended early. Notes may be incomplete.</p>
        <p class="notes"><template v-for="(part, i) in parts" :key="i"><a v-if="i % 2 && source(part)" :href="source(part)" target="_blank" rel="noreferrer">{{ part }}</a><template v-else>{{ part }}</template></template></p>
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
.notes { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.65; }
.notes a { color: inherit; text-decoration: underline; }
</style>
