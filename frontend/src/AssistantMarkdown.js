import { createElement } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

function normalizeMarkdownText(text) {
  let normalized = text

  normalized = normalized.replace(/^(\s*)\\(#{1,6})(?=\s+\S)/, '$1$2')
  normalized = normalized.replace(/^(\s*)\\([-+*])(?=\s+\S)/, '$1$2')
  normalized = normalized.replace(/^(\s*)\\(\d{1,9}[.)])(?=\s+\S)/, '$1$2')
  normalized = normalized.replace(/^(\s*)\\([-*_~]{3,})\s*$/, '$1$2')

  normalized = normalized.replace(/\\\*\\\*([\s\S]+?)\\\*\\\*/g, '**$1**')
  normalized = normalized.replace(/\\_\\_([\s\S]+?)\\_\\_/g, '__$1__')
  normalized = normalized.replace(/\\(\*\*|__)(.+?)\\\1/g, '$1$2$1')
  normalized = normalized.replace(/\\([*_])([^*_]+?)\\\1/g, '$1$2$1')
  return normalized
}

function parseTableRow(line) {
  const cells = ['']
  let codeTicks = 0
  let pipeCount = 0

  for (let index = 0; index < line.length; index += 1) {
    const character = line[index]
    if (character === '`') {
      let end = index + 1
      while (line[end] === '`') end += 1
      const tickCount = end - index
      cells[cells.length - 1] += line.slice(index, end)
      if (codeTicks === 0) codeTicks = tickCount
      else if (codeTicks === tickCount) codeTicks = 0
      index = end - 1
      continue
    }

    if (codeTicks === 0 && character === '\\' && line[index + 1] === '|') {
      pipeCount += 1
      cells.push('')
      index += 1
      continue
    }
    if (codeTicks === 0 && character === '|') {
      pipeCount += 1
      cells.push('')
      continue
    }
    cells[cells.length - 1] += character
  }

  if (/^\s*\\?\|/.test(line) && cells[0].trim() === '') cells.shift()
  if (/\\?\|\s*$/.test(line) && cells.at(-1).trim() === '') cells.pop()
  return { cells, pipeCount }
}

function normalizeTablePipes(line) {
  let result = ''
  let codeTicks = 0

  for (let index = 0; index < line.length; index += 1) {
    const character = line[index]
    if (character === '`') {
      let end = index + 1
      while (line[end] === '`') end += 1
      const tickCount = end - index
      result += line.slice(index, end)
      if (codeTicks === 0) codeTicks = tickCount
      else if (codeTicks === tickCount) codeTicks = 0
      index = end - 1
      continue
    }

    if (codeTicks === 0 && character === '\\' && line[index + 1] === '|') {
      result += '|'
      index += 1
      continue
    }
    result += character
  }

  return result
}

function normalizeMarkdownLine(line) {
  const normalizedLine = line.replace(/\\(`+)([^`]+?)\\\1/g, '$1$2$1')
  const inlineCodePattern = /(`+)[\s\S]*?\1/g
  let result = ''
  let lastIndex = 0
  let match = inlineCodePattern.exec(normalizedLine)

  while (match) {
    result += normalizeMarkdownText(normalizedLine.slice(lastIndex, match.index))
    result += match[0]
    lastIndex = inlineCodePattern.lastIndex
    match = inlineCodePattern.exec(normalizedLine)
  }

  return result + normalizeMarkdownText(normalizedLine.slice(lastIndex))
}

export function normalizeEscapedMarkdown(source) {
  if (typeof source !== 'string') return ''

  const parts = source.split(/(\r?\n)/)
  const lines = []
  const endings = []
  const fencedLines = []
  let fence = null
  for (let index = 0; index < parts.length; index += 2) {
    let line = parts[index]
    const fenceMatch = line.match(/^(\s*)(\\?)(`{3,}|~{3,})(.*)$/)
    if (fence) {
      if (
        fenceMatch
        && fenceMatch[3][0] === fence.character
        && fenceMatch[3].length >= fence.length
        && /^\s*$/.test(fenceMatch[4])
      ) {
        fence = null
        line = `${fenceMatch[1]}${fenceMatch[3]}${fenceMatch[4]}`
      }
      lines.push(line)
      endings.push(parts[index + 1] || '')
      fencedLines.push(true)
      continue
    }

    if (fenceMatch) {
      fence = {
        character: fenceMatch[3][0],
        length: fenceMatch[3].length,
      }
      line = `${fenceMatch[1]}${fenceMatch[3]}${fenceMatch[4]}`
      lines.push(line)
      endings.push(parts[index + 1] || '')
      fencedLines.push(true)
      continue
    }

    lines.push(normalizeMarkdownLine(line))
    endings.push(parts[index + 1] || '')
    fencedLines.push(false)
  }

  for (let index = 0; index < lines.length - 1; index += 1) {
    if (fencedLines[index] || fencedLines[index + 1]) continue

    const header = parseTableRow(lines[index])
    const separator = parseTableRow(lines[index + 1])
    if (
      header.pipeCount === 0
      || header.cells.length === 0
      || separator.cells.length !== header.cells.length
      || separator.pipeCount === 0
    ) {
      continue
    }

    const separatorCells = separator.cells.map((cell) => cell.trim().replace(/\s+/g, ''))
    if (!separatorCells.every((cell) => /^:?-+:?$/.test(cell))) continue

    lines[index] = normalizeTablePipes(lines[index])
    if (separator.cells.some((cell, cellIndex) => cell.trim() !== separatorCells[cellIndex])) {
      lines[index + 1] = `| ${separatorCells.join(' | ')} |`
    } else {
      lines[index + 1] = normalizeTablePipes(lines[index + 1])
    }

    const columnCount = header.cells.length
    let rowIndex = index + 2
    while (
      rowIndex < lines.length
      && !fencedLines[rowIndex]
      && lines[rowIndex].trim()
    ) {
      const row = parseTableRow(lines[rowIndex])
      if (row.pipeCount === 0 || row.cells.length !== columnCount) break
      lines[rowIndex] = normalizeTablePipes(lines[rowIndex])
      rowIndex += 1
    }
    index = rowIndex - 1
  }

  return lines.map((line, index) => line + endings[index]).join('')
}

function safeMarkdownUrl(url) {
  if (typeof url !== 'string') return ''
  const candidate = url.trim()
  if (!candidate) return ''
  if (/^(?:\/|#|\?|\.\.?\/)/.test(candidate)) return candidate

  try {
    const parsedUrl = new URL(candidate)
    return ['http:', 'https:', 'mailto:'].includes(parsedUrl.protocol)
      ? candidate
      : ''
  } catch {
    return ''
  }
}

const markdownComponents = {
  a({ children, href, title }) {
    const safeHref = safeMarkdownUrl(href)
    if (!safeHref) return createElement('span', null, children)

    return createElement(
      'a',
      {
        href: safeHref,
        title,
        target: '_blank',
        rel: 'noopener noreferrer',
      },
      children,
    )
  },
  code({ children, className }) {
    return createElement('code', { className }, children)
  },
  img({ alt }) {
    return createElement('span', null, alt || '')
  },
  pre({ children }) {
    return createElement('pre', { className: 'assistant-markdown-code-block' }, children)
  },
  table({ children }) {
    return createElement(
      'div',
      {
        className: 'assistant-markdown-table-scroll',
        role: 'region',
        'aria-label': 'Scrollable response table',
        tabIndex: 0,
      },
      createElement('table', null, children),
    )
  },
}

export default function AssistantMarkdown({ children }) {
  return createElement(
    'div',
    { className: 'assistant-markdown' },
    createElement(
      ReactMarkdown,
      {
        remarkPlugins: [remarkGfm],
        components: markdownComponents,
        urlTransform: safeMarkdownUrl,
      },
      normalizeEscapedMarkdown(children),
    ),
  )
}
