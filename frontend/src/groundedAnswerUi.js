const CITATION_TYPES = new Set([
  'exact_pdf_page',
  'document_only',
  'legacy_page_unknown',
])

const UNSAFE_EVIDENCE_FALLBACK = 'untrusted_instruction_content'
const UNSAFE_EVIDENCE_NOTICE =
  'The retrieved content could not be used as safe answer evidence.'

export function getAnswerDisplayState(scope, answerStatus) {
  const status = answerStatus && typeof answerStatus === 'object'
    && !Array.isArray(answerStatus)
    ? answerStatus
    : {}

  if (scope === 'general') {
    if (status.generation_status === 'generation_unavailable') {
      return { label: 'Generation unavailable', tone: 'error' }
    }
    if (status.generation_status === 'generation_error') {
      return { label: 'Generation error', tone: 'error' }
    }
    if (status.generation_status === 'generation_successful') {
      return { label: 'General conversation', tone: 'neutral' }
    }
    return { label: 'General conversation · status not reported', tone: 'neutral' }
  }

  if (
    status.retrieval_status === 'retrieval_unavailable'
    || status.evidence_status === 'retrieval_unavailable'
  ) {
    return { label: 'Retrieval unavailable', tone: 'error' }
  }
  if (status.fallback_reason === UNSAFE_EVIDENCE_FALLBACK) {
    return { label: 'Safety abstention', tone: 'warning' }
  }
  if (status.generation_status === 'generation_unavailable') {
    return { label: 'Generation unavailable', tone: 'error' }
  }
  if (status.evidence_status === 'evidence_insufficient') {
    return { label: 'Insufficient evidence', tone: 'warning' }
  }
  if (status.generation_status === 'generation_skipped') {
    return { label: 'Answer not generated', tone: 'warning' }
  }
  if (
    status.retrieval_status === 'retrieval_successful'
    && status.evidence_status === 'evidence_found'
    && status.generation_status === 'generation_successful'
  ) {
    return { label: 'Grounded document answer', tone: 'success' }
  }
  return { label: 'Document answer status not reported', tone: 'neutral' }
}

export function getEvidenceDisplayState(scope, answerStatus) {
  const status = answerStatus && typeof answerStatus === 'object'
    && !Array.isArray(answerStatus)
    ? answerStatus
    : {}

  if (scope === 'general') {
    return {
      showRetrievedEvidence: false,
      showAnswerCitations: false,
      safetyNotice: null,
    }
  }
  if (status.fallback_reason === UNSAFE_EVIDENCE_FALLBACK) {
    return {
      showRetrievedEvidence: false,
      showAnswerCitations: false,
      safetyNotice: UNSAFE_EVIDENCE_NOTICE,
    }
  }

  const successfulGroundedAnswer = (
    status.retrieval_status === 'retrieval_successful'
    && status.evidence_status === 'evidence_found'
    && status.generation_status === 'generation_successful'
  )
  if (!successfulGroundedAnswer) {
    return {
      showRetrievedEvidence: false,
      showAnswerCitations: false,
      safetyNotice: null,
    }
  }

  return {
    showRetrievedEvidence: true,
    showAnswerCitations: true,
    safetyNotice: null,
  }
}

export function getProviderLabel(provider, answerMethod, scope) {
  if (
    provider === 'rule_based_extractive'
    || answerMethod === 'local_extractive_document_answer'
  ) {
    return 'Local extractive answer (no generative model used)'
  }
  if (
    scope !== 'general'
    && provider === 'gemini_api'
    && answerMethod === 'gemini_grounded_generation'
  ) {
    return 'Gemini-grounded answer'
  }
  if (provider === 'gemini_api' && scope === 'general') {
    return 'Gemini (general conversation)'
  }

  const labels = {
    gemini_api: 'Gemini',
    ollama_local: 'Qwen / Ollama',
    local_knowledge_fallback: 'Local Knowledge Assistant fallback',
    local_knowledge_assistant: 'Local Knowledge Assistant fallback',
    provider_unavailable: 'Provider unavailable',
    generation_error: 'Generation error',
    rule_based_context_fallback: 'Rule-based fallback (no generative model answered)',
    generation_unavailable: 'Unavailable (no generative provider responded)',
    generation_skipped: 'Generation skipped',
  }
  return labels[provider] || provider || 'Provider not reported'
}

export function getStorageBackendLabel(storageBackend) {
  if (typeof storageBackend !== 'string') return 'storage backend not reported'

  switch (storageBackend.trim().toLowerCase()) {
    case 'local_json':
      return 'local JSON index'
    case 'chromadb':
      return 'ChromaDB index'
    default:
      return 'storage backend not reported'
  }
}

export function groupDocumentStatuses(documents) {
  if (!Array.isArray(documents)) return []

  const groups = new Map()
  for (const document of documents) {
    if (!document || typeof document !== 'object' || Array.isArray(document)) continue
    const filename = typeof document.filename === 'string' && document.filename.trim()
      ? document.filename.trim()
      : 'Unknown filename'
    if (!groups.has(filename)) groups.set(filename, [])
    groups.get(filename).push(document)
  }

  return Array.from(groups, ([filename, records]) => ({ filename, records }))
}

export function documentStatusLabel(status) {
  const labels = {
    uploaded: 'Uploaded',
    processing: 'Processing',
    indexed: 'Indexed',
    duplicate: 'Duplicate content',
    failed: 'Failed',
  }
  return labels[status] || 'Status unknown'
}

export function documentStatusTone(status) {
  if (status === 'indexed') return 'success'
  if (status === 'duplicate') return 'warning'
  if (status === 'failed') return 'error'
  return 'neutral'
}

function citationTypeLabel(citationType, pageNumber) {
  if (citationType === 'exact_pdf_page') {
    return Number.isSafeInteger(pageNumber) && pageNumber > 0
      ? `Exact PDF page ${pageNumber}`
      : 'PDF page metadata unavailable'
  }
  if (citationType === 'document_only') {
    return 'Document only · no page number'
  }
  if (citationType === 'legacy_page_unknown') {
    return 'Legacy PDF citation · page unknown'
  }
  return 'Page information not provided'
}

export function normalizeAnswerCitations(rawCitations) {
  if (!Array.isArray(rawCitations)) return []

  const seenCitationIds = new Set()
  return rawCitations
    .filter((citation) => (
      citation && typeof citation === 'object' && !Array.isArray(citation)
    ))
    .map((citation, index) => {
      const citationId = typeof citation.citation_id === 'string'
        && /^E\d+$/.test(citation.citation_id)
        ? citation.citation_id
        : null
      if (citationId && seenCitationIds.has(citationId)) return null
      if (citationId) seenCitationIds.add(citationId)

      const citationType = CITATION_TYPES.has(citation.citation_type)
        ? citation.citation_type
        : null
      const pageNumber = Number.isSafeInteger(citation.page_number)
        && citation.page_number > 0
        ? citation.page_number
        : null
      const textValue = (value) => (
        typeof value === 'string' && value.trim() ? value.trim() : ''
      )

      return {
        key: citationId || `${textValue(citation.chunk_id) || 'citation'}-${index}`,
        citationId,
        filename: textValue(citation.filename),
        documentId: textValue(citation.document_id),
        chunkId: textValue(citation.chunk_id),
        citationType,
        pageNumber: citationType === 'exact_pdf_page' ? pageNumber : null,
        citationTypeLabel: citationTypeLabel(
          citationType,
          citationType === 'exact_pdf_page' ? pageNumber : null,
        ),
        snippet: textValue(citation.snippet),
      }
    })
    .filter(Boolean)
}

export function scopeLabel(scope, selectedFilename = '') {
  if (scope === 'selected_document') {
    return selectedFilename
      ? `Selected Document · ${selectedFilename}`
      : 'Selected Document'
  }
  if (scope === 'all_documents') return 'All Documents'
  if (scope === 'general') return 'General'
  return 'Scope not reported'
}

export function createChatRequestPayload(
  query,
  sessionId,
  scope,
  selectedDocumentId,
) {
  return {
    query,
    session_id: sessionId,
    search_mode: 'hybrid',
    target_lang: 'en',
    knowledge_scope: scope,
    ...(scope === 'selected_document'
      ? { filters: { document_id: selectedDocumentId } }
      : {}),
  }
}
