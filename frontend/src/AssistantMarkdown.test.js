import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import AssistantMarkdown, { normalizeEscapedMarkdown } from './AssistantMarkdown.js'

function renderMarkdown(markdown) {
  return renderToStaticMarkup(createElement(AssistantMarkdown, null, markdown))
}

test('renders headings, emphasis, lists, and horizontal rules', () => {
  const html = renderMarkdown(
    '# Project overview\n\n**Bold** and *italic*.\n\n- First\n- Second\n\n1. Step one\n2. Step two\n\n---',
  )

  assert.match(html, /<h1>Project overview<\/h1>/)
  assert.match(html, /<strong>Bold<\/strong>/)
  assert.match(html, /<em>italic<\/em>/)
  assert.match(html, /<ul>/)
  assert.match(html, /<ol>/)
  assert.match(html, /<hr\/?>/)
})

test('renders GFM tables inside a horizontally scrollable region', () => {
  const html = renderMarkdown(
    '| Module | Purpose |\n| --- | --- |\n| Metering | Store readings |',
  )

  assert.match(html, /class="assistant-markdown-table-scroll"/)
  assert.match(html, /role="region"/)
  assert.match(html, /<table>/)
  assert.match(html, /<th>Module<\/th>/)
  assert.match(html, /<td>Store readings<\/td>/)
})

test('renders inline and fenced code while preserving code content', () => {
  const html = renderMarkdown(
    'Use `SELECT * FROM readings`.\n\n```sql\nSELECT * FROM readings;\n```',
  )

  assert.match(html, /<code>SELECT \* FROM readings<\/code>/)
  assert.match(html, /assistant-markdown-code-block/)
  assert.match(html, /language-sql/)
  assert.match(html, /SELECT \* FROM readings;/)
})

test('normalizes escaped Markdown markers without rewriting code contents', () => {
  const markdown = [
    String.raw`\# Project overview`,
    '',
    String.raw`\*\*Bold\*\* and \*italic\*.`,
    '',
    String.raw`\- First item`,
    '',
    String.raw`\| Module \| Purpose \|`,
    String.raw`\| --- \| --- \|`,
    String.raw`\| Metering \| Store readings \|`,
    '',
    '```text',
    String.raw`\*\*literal code\*\*`,
    '```',
  ].join('\n')
  const html = renderMarkdown(markdown)

  assert.match(html, /<h1>Project overview<\/h1>/)
  assert.match(html, /<strong>Bold<\/strong> and <em>italic<\/em>/)
  assert.match(html, /<ul>/)
  assert.match(html, /<table>/)
  assert.match(html, /\\\*\\\*literal code\\\*\\\*/)
  assert.equal(
    normalizeEscapedMarkdown('```text\n\\*\\*literal\\*\\*\n```'),
    '```text\n\\*\\*literal\\*\\*\n```',
  )
})

test('renders the escaped PulseNet energy-readings table with inline code cells', () => {
  const markdown = [
    '\\| `reading_id` \\| `meter_id` \\| `energy_kwh`',
    '\\| :-- - \\| ---: \\| -- -',
    '\\| `pulse-001` \\| `meter-007` \\| 12.4',
  ].join('\n')
  const html = renderMarkdown(markdown)

  assert.match(html, /<table>/)
  assert.match(html, /<th(?:\s[^>]*)?><code>reading_id<\/code><\/th>/)
  assert.match(html, /<th(?:\s[^>]*)?><code>meter_id<\/code><\/th>/)
  assert.match(html, /<td>12\.4<\/td>/)
  assert.match(html, /assistant-markdown-table-scroll/)
})

test('leaves escaped pipes in prose, inline code, fenced code, and invalid tables unchanged', () => {
  const examples = [
    String.raw`Use \| as a literal separator.`,
    'Use `left\\|right` as code.',
    '```text\n\\| literal code pipe\n```',
    '\\| Header \\| Value\n\\| --- \\| not-a-separator\n\\| row \\| value',
  ]

  for (const example of examples) {
    assert.equal(normalizeEscapedMarkdown(example), example)
  }

  assert.doesNotMatch(renderMarkdown(examples[3]), /<table>/)
})

test('allows safe links and blocks unsafe protocols and raw HTML', () => {
  const html = renderMarkdown(
    '[Safe](https://example.com) [Unsafe](javascript:alert(1)) <img src=x onerror=alert(1)>',
  )

  assert.match(html, /href="https:\/\/example\.com"/)
  assert.match(html, /rel="noopener noreferrer"/)
  assert.doesNotMatch(html, /href="javascript:/i)
  assert.doesNotMatch(html, /<img\b/i)
  assert.match(html, /&lt;img/)
})
