import assert from 'node:assert/strict'
import test from 'node:test'

import {
  createChatRequestPayload,
  documentStatusLabel,
  documentStatusTone,
  getAnswerDisplayState,
  getEvidenceDisplayState,
  getProviderLabel,
  getStorageBackendLabel,
  groupDocumentStatuses,
  normalizeAnswerCitations,
  scopeLabel,
} from './groundedAnswerUi.js'

test('only a fully successful document response is labeled grounded', () => {
  assert.deepEqual(
    getAnswerDisplayState('selected_document', {
      retrieval_status: 'retrieval_successful',
      evidence_status: 'evidence_found',
      generation_status: 'generation_successful',
    }),
    { label: 'Grounded document answer', tone: 'success' },
  )
  assert.notEqual(
    getAnswerDisplayState('all_documents', {
      evidence_status: 'evidence_insufficient',
      generation_status: 'generation_skipped',
    }).tone,
    'success',
  )
  assert.equal(
    getAnswerDisplayState('all_documents', {
      retrieval_status: 'retrieval_successful',
      evidence_status: 'evidence_insufficient',
      generation_status: 'generation_skipped',
    }).label,
    'Insufficient evidence',
  )
})

test('retrieval and generation failures are displayed distinctly', () => {
  assert.equal(
    getAnswerDisplayState('all_documents', {
      retrieval_status: 'retrieval_unavailable',
      generation_status: 'generation_skipped',
    }).label,
    'Retrieval unavailable',
  )
  assert.equal(
    getAnswerDisplayState('selected_document', {
      retrieval_status: 'retrieval_successful',
      evidence_status: 'evidence_found',
      generation_status: 'generation_unavailable',
    }).label,
    'Generation unavailable',
  )
  assert.equal(
    getAnswerDisplayState('selected_document', null).label,
    'Document answer status not reported',
  )
})

test('safety abstentions hide retrieved excerpts', () => {
  const status = {
    retrieval_status: 'retrieval_successful',
    evidence_status: 'evidence_insufficient',
    generation_status: 'generation_skipped',
    fallback_reason: 'untrusted_instruction_content',
  }

  assert.deepEqual(
    getEvidenceDisplayState('selected_document', status),
    {
      showRetrievedEvidence: false,
      showAnswerCitations: false,
      safetyNotice: 'The retrieved content could not be used as safe answer evidence.',
    },
  )
  assert.equal(getAnswerDisplayState('selected_document', status).label, 'Safety abstention')
})

test('safety abstentions hide fallback retrieval citations', () => {
  const status = {
    retrieval_status: 'retrieval_successful',
    evidence_status: 'evidence_insufficient',
    generation_status: 'generation_skipped',
    fallback_reason: 'untrusted_instruction_content',
  }

  assert.equal(
    getEvidenceDisplayState('selected_document', status).showAnswerCitations,
    false,
  )
})

test('ordinary insufficient evidence hides retrieval fallback citations without a safety notice', () => {
  const status = {
    retrieval_status: 'retrieval_successful',
    evidence_status: 'evidence_insufficient',
    generation_status: 'generation_skipped',
    fallback_reason: null,
  }

  assert.deepEqual(
    getEvidenceDisplayState('all_documents', status),
    {
      showRetrievedEvidence: false,
      showAnswerCitations: false,
      safetyNotice: null,
    },
  )
  assert.equal(getAnswerDisplayState('all_documents', status).label, 'Insufficient evidence')
})

test('successful grounded answers keep their answer citations visible', () => {
  const status = {
    retrieval_status: 'retrieval_successful',
    evidence_status: 'evidence_found',
    generation_status: 'generation_successful',
  }
  const citations = normalizeAnswerCitations([{
    citation_id: 'E1',
    filename: 'preparedness.pdf',
    page_number: 2,
    citation_type: 'exact_pdf_page',
    snippet: 'Move to higher ground.',
  }])

  assert.deepEqual(
    getEvidenceDisplayState('selected_document', status),
    {
      showRetrievedEvidence: true,
      showAnswerCitations: true,
      safetyNotice: null,
    },
  )
  assert.equal(citations[0].snippet, 'Move to higher ground.')
})

test('general chat is not presented as document-grounded', () => {
  assert.equal(
    getAnswerDisplayState('general', {
      retrieval_status: 'retrieval_skipped',
      evidence_status: 'not_applicable',
      generation_status: 'generation_successful',
    }).label,
    'General conversation',
  )
  assert.equal(
    getProviderLabel('gemini_api', 'gemini_general_generation', 'general'),
    'Gemini (general conversation)',
  )
  assert.equal(getProviderLabel('ollama_local', 'ollama_general_generation'), 'Qwen / Ollama')
  assert.equal(
    getProviderLabel('local_knowledge_fallback', 'local_knowledge_fallback'),
    'Local Knowledge Assistant fallback',
  )
  assert.equal(getProviderLabel('provider_unavailable'), 'Provider unavailable')
  assert.equal(
    getAnswerDisplayState('general', {
      generation_status: 'generation_error',
    }).label,
    'Generation error',
  )
  assert.equal(
    getProviderLabel('rule_based_extractive', 'local_extractive_document_answer'),
    'Local extractive answer (no generative model used)',
  )
  assert.deepEqual(
    getEvidenceDisplayState('general', {
      retrieval_status: 'retrieval_successful',
      evidence_status: 'evidence_found',
      generation_status: 'generation_successful',
    }),
    {
      showRetrievedEvidence: false,
      showAnswerCitations: false,
      safetyNotice: null,
    },
  )
})

test('citations distinguish exact PDF pages, document-only, and legacy pages', () => {
  const citations = normalizeAnswerCitations([
    {
      citation_id: 'E1',
      filename: 'evacuation.pdf',
      document_id: 'doc-1',
      chunk_id: 'doc-1_chunk_0',
      page_number: 4,
      citation_type: 'exact_pdf_page',
      snippet: 'Route A is open.',
    },
    {
      citation_id: 'E2',
      filename: 'notes.txt',
      chunk_id: 'doc-2_chunk_0',
      page_number: 99,
      citation_type: 'document_only',
      snippet: 'Contact the shelter.',
    },
    {
      citation_id: 'E3',
      filename: 'legacy.pdf',
      citation_type: 'legacy_page_unknown',
      snippet: 'Legacy source.',
    },
  ])

  assert.equal(citations[0].citationTypeLabel, 'Exact PDF page 4')
  assert.equal(citations[0].documentId, 'doc-1')
  assert.equal(citations[1].pageNumber, null)
  assert.equal(citations[1].citationTypeLabel, 'Document only · no page number')
  assert.equal(citations[2].pageNumber, null)
  assert.equal(citations[2].citationTypeLabel, 'Legacy PDF citation · page unknown')
})

test('missing citation metadata is safe and duplicate evidence IDs are removed', () => {
  assert.deepEqual(normalizeAnswerCitations(null), [])
  const citations = normalizeAnswerCitations([
    { citation_id: 'E1', snippet: '<img src=x onerror=alert(1)>' },
    { citation_id: 'E1', snippet: 'duplicate' },
    null,
    { filename: 'unknown.txt' },
  ])

  assert.equal(citations.length, 2)
  assert.equal(citations[0].snippet, '<img src=x onerror=alert(1)>')
  assert.equal(citations[0].citationTypeLabel, 'Page information not provided')
  assert.equal(citations[1].citationId, null)
  assert.equal(citations[1].pageNumber, null)
})

test('answer citations preserve claim-relevant supporting excerpts', () => {
  const excerpt = [
    'High priority:',
    '- People trapped inside flooded buildings.',
    '- Elderly people and children requiring evacuation.',
    '- Areas where water levels are continuing to rise.',
  ].join('\n')
  const [citation] = normalizeAnswerCitations([{
    citation_id: 'E1',
    filename: 'demo_flood_response_v2.txt',
    citation_type: 'document_only',
    page_number: null,
    snippet: excerpt,
  }])

  assert.equal(citation.snippet, excerpt)
  assert.equal(citation.pageNumber, null)
  assert.equal(citation.citationTypeLabel, 'Document only · no page number')
})

test('chat requests preserve General, Selected Document, and All Documents scopes', () => {
  const general = createChatRequestPayload('Hello', 'session', 'general', '')
  const selected = createChatRequestPayload(
    'What is the route?',
    'session',
    'selected_document',
    'doc-7',
  )
  const all = createChatRequestPayload('Summarize the plans', 'session', 'all_documents', '')

  assert.equal(general.knowledge_scope, 'general')
  assert.equal('filters' in general, false)
  assert.deepEqual(selected.filters, { document_id: 'doc-7' })
  assert.equal(all.knowledge_scope, 'all_documents')
  assert.equal('filters' in all, false)
  assert.equal(scopeLabel('selected_document', 'plan.pdf'), 'Selected Document · plan.pdf')
  assert.equal(scopeLabel('all_documents'), 'All Documents')
})

test('storage labels reflect known backends and safely handle missing or unknown values', () => {
  assert.equal(getStorageBackendLabel('local_json'), 'local JSON index')
  assert.equal(getStorageBackendLabel('chromadb'), 'ChromaDB index')
  assert.equal(getStorageBackendLabel(undefined), 'storage backend not reported')
  assert.equal(getStorageBackendLabel('unknown-store'), 'storage backend not reported')
})

test('document status groups retain distinct upload attempts and statuses', () => {
  const records = [
    { document_id: 'indexed-id', filename: 'response.txt', status: 'indexed' },
    { document_id: 'failed-id', filename: 'response.txt', status: 'failed' },
    {
      document_id: 'duplicate-id',
      filename: 'response.txt',
      status: 'duplicate',
      duplicate_of_document_id: 'indexed-id',
    },
    { document_id: 'other-id', filename: 'response-v2.txt', status: 'indexed' },
  ]
  const groups = groupDocumentStatuses(records)

  assert.equal(groups.length, 2)
  assert.equal(groups[0].filename, 'response.txt')
  assert.deepEqual(
    groups[0].records.map(({ document_id }) => document_id),
    ['indexed-id', 'failed-id', 'duplicate-id'],
  )
  assert.equal(groups[0].records[2].duplicate_of_document_id, 'indexed-id')
  assert.deepEqual(
    ['indexed', 'failed', 'duplicate'].map(documentStatusLabel),
    ['Indexed', 'Failed', 'Duplicate content'],
  )
  assert.deepEqual(
    ['indexed', 'failed', 'duplicate'].map(documentStatusTone),
    ['success', 'error', 'warning'],
  )
  assert.deepEqual(groupDocumentStatuses(null), [])
})
