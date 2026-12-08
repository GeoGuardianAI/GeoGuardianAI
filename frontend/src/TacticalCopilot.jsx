import { useEffect, useRef, useState } from 'react'
import './TacticalCopilot.css'
import { apiUrl } from './apiConfig'
import AssistantMarkdown from './AssistantMarkdown'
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
} from './groundedAnswerUi'

const SESSION_STORAGE_KEY = 'geoguardian.ai.session_id'
const SESSION_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const SUGGESTED_PROMPTS = [
  'Explain the current disaster response workflow.',
  'Help analyze an uploaded disaster management document.',
  'Explain an AI/ML concept.',
  'Help prepare an emergency response plan.',
]

const priorityLabels = {
  1: 'HIGH',
  2: 'MEDIUM',
  3: 'LOW',
}

function extractPriority(response) {
  const match = response.match(
    /\bpriority(?:\s+level)?\s*(?::|=|-|\bis\b)?\s*(1|2|3|high|medium|low)\b/i,
  )
  if (!match) return null

  const value = match[1].toLowerCase()
  const priority = /^\d$/.test(value)
    ? Number(value)
    : { high: 1, medium: 2, low: 3 }[value]

  return { priority, label: priorityLabels[priority] }
}

function createSessionId() {
  try {
    const sessionId = globalThis.crypto?.randomUUID?.()
    return sessionId && SESSION_ID_PATTERN.test(sessionId) ? sessionId : null
  } catch {
    return null
  }
}

function getOrCreateSessionId() {
  try {
    const storedSessionId = globalThis.sessionStorage.getItem(SESSION_STORAGE_KEY)
    if (storedSessionId && SESSION_ID_PATTERN.test(storedSessionId)) {
      return storedSessionId
    }

    const sessionId = createSessionId()
    if (!sessionId) return null
    globalThis.sessionStorage.setItem(SESSION_STORAGE_KEY, sessionId)
    return sessionId
  } catch {
    return null
  }
}

function createMessage(role, content, details = {}) {
  return {
    id: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`,
    role,
    content,
    ...details,
  }
}

function AnswerStatus({ scope, status }) {
  const displayState = getAnswerDisplayState(scope, status)
  return (
    <span className={`tactical-answer-state tactical-answer-state-${displayState.tone}`}>
      Answer status: {displayState.label}
    </span>
  )
}

export default function TacticalCopilot({
  isActive = true,
  onApproveRecommendation,
  approvalDisabled = false,
}) {
  const [query, setQuery] = useState('')
  const [sessionId, setSessionId] = useState(getOrCreateSessionId)
  const [messages, setMessages] = useState([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(() => sessionId
    ? ''
    : 'Unable to initialize an isolated browser session. Enable session storage and reload.')
  const [providerStatus, setProviderStatus] = useState({
    tone: 'neutral',
    label: 'Provider status not checked',
  })
  const [incidentContext, setIncidentContext] = useState('')
  const [incidentReview, setIncidentReview] = useState(null)
  const [incidentReviewLoading, setIncidentReviewLoading] = useState(false)
  const [incidentReviewError, setIncidentReviewError] = useState('')
  const [documents, setDocuments] = useState([])
  const [documentsLoading, setDocumentsLoading] = useState(true)
  const [documentsError, setDocumentsError] = useState('')
  const [knowledgeScope, setKnowledgeScope] = useState('general')
  const [selectedDocumentId, setSelectedDocumentId] = useState('')
  const [selectedFile, setSelectedFile] = useState(null)
  const [uploading, setUploading] = useState(false)
  const [uploadStatus, setUploadStatus] = useState(null)
  const [uploadError, setUploadError] = useState('')
  const messagesEndRef = useRef(null)
  const queryInputRef = useRef(null)
  const selectedDocument = knowledgeScope === 'selected_document'
    ? documents.find((document) => document.document_id === selectedDocumentId)
    : null

  useEffect(() => {
    if (!isActive || (messages.length === 0 && !loading)) return
    messagesEndRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' })
  }, [isActive, messages, loading])

  const refreshDocuments = async () => {
    setDocumentsLoading(true)
    setDocumentsError('')
    try {
      const result = await fetch(apiUrl('/documents'))
      const data = await result.json().catch(() => null)
      if (!result.ok) {
        throw new Error(data?.detail || `Document list failed with status ${result.status}.`)
      }
      if (!Array.isArray(data)) {
        throw new Error('The document service returned an invalid status list.')
      }
      setDocuments(data)
      setSelectedDocumentId((current) => (
        data.some((document) => document.document_id === current && document.status === 'indexed')
          ? current
          : ''
      ))
    } catch (requestError) {
      setDocumentsError(requestError instanceof Error
        ? requestError.message
        : 'Document statuses could not be loaded.')
    } finally {
      setDocumentsLoading(false)
    }
  }

  useEffect(() => {
    let active = true
    const loadDocuments = async () => {
      try {
        const result = await fetch(apiUrl('/documents'))
        const data = await result.json().catch(() => null)
        if (!result.ok) {
          throw new Error(data?.detail || `Document list failed with status ${result.status}.`)
        }
        if (!Array.isArray(data)) {
          throw new Error('The document service returned an invalid status list.')
        }
        if (!active) return
        setDocuments(data)
        setSelectedDocumentId((current) => (
          data.some((document) => document.document_id === current && document.status === 'indexed')
            ? current
            : ''
        ))
      } catch (requestError) {
        if (!active) return
        setDocumentsError(requestError instanceof Error
          ? requestError.message
          : 'Document statuses could not be loaded.')
      } finally {
        if (active) setDocumentsLoading(false)
      }
    }
    loadDocuments()
    return () => {
      active = false
    }
  }, [])

  const uploadDocument = async (event) => {
    event.preventDefault()
    if (!selectedFile || uploading) return
    const extension = selectedFile.name.split('.').pop()?.toLowerCase()
    if (!['txt', 'pdf'].includes(extension)) {
      setUploadError('Choose a TXT or PDF document.')
      setUploadStatus({ filename: selectedFile.name, status: 'failed' })
      return
    }

    setUploading(true)
    setUploadError('')
    setUploadStatus({ filename: selectedFile.name, status: 'processing' })
    const formData = new FormData()
    formData.append('file', selectedFile)

    try {
      const result = await fetch(apiUrl('/upload-document'), {
        method: 'POST',
        body: formData,
      })
      const data = await result.json().catch(() => null)
      if (!result.ok) {
        throw new Error(data?.detail || `Document upload failed with status ${result.status}.`)
      }
      if (data?.status === 'duplicate') {
        if (
          typeof data.document_id !== 'string'
          || typeof data.duplicate_of_document_id !== 'string'
          || typeof data.duplicate_of_filename !== 'string'
          || data.duplicate_of_status !== 'indexed'
        ) {
          throw new Error('The document service returned incomplete duplicate details.')
        }
        setUploadStatus({
          document_id: data.document_id,
          filename: data.filename,
          status: 'duplicate',
          duplicate_of_document_id: data.duplicate_of_document_id,
          duplicate_of_filename: data.duplicate_of_filename,
          duplicate_of_status: data.duplicate_of_status,
        })
        setSelectedFile(null)
        await refreshDocuments()
        return
      }
      if (typeof data?.document_id !== 'string' || data.status !== 'success') {
        throw new Error('The document service returned an incomplete indexing response.')
      }

      setUploadStatus({
        document_id: data.document_id,
        filename: data.filename,
        status: 'indexed',
        chunks_indexed: data.chunks_indexed,
        storage_backend: data.storage_backend,
        embedding_provider: data.embedding_provider,
      })
      setSelectedDocumentId(data.document_id)
      setSelectedFile(null)
      await refreshDocuments()
    } catch (requestError) {
      setUploadStatus((current) => current ? { ...current, status: 'failed' } : null)
      setUploadError(requestError instanceof Error
        ? requestError.message
        : 'The document could not be processed.')
      await refreshDocuments()
    } finally {
      setUploading(false)
    }
  }

  const sendMessage = async (event) => {
    event?.preventDefault()
    const messageText = query.trim()
    if (!messageText || loading) return
    if (!sessionId) {
      setError('Unable to initialize an isolated browser session. Enable session storage and reload.')
      return
    }
    if (knowledgeScope === 'selected_document' && !selectedDocumentId) {
      setError('Select an indexed document, or switch to General conversation.')
      return
    }

    setLoading(true)
    setError('')
    setMessages((current) => [...current, createMessage('user', messageText)])
    setQuery('')
    const requestScope = knowledgeScope
    const requestSelectedDocumentId = selectedDocumentId
    const requestSelectedFilename = requestScope === 'selected_document'
      ? documents.find((document) => document.document_id === requestSelectedDocumentId)?.filename || ''
      : ''

    try {
      const result = await fetch(apiUrl('/chat'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(createChatRequestPayload(
          messageText,
          sessionId,
          requestScope,
          requestSelectedDocumentId,
        )),
      })
      const data = await result.json().catch(() => null)

      if (!result.ok) {
        throw new Error(data?.detail || `The AI service could not process the request (HTTP ${result.status}).`)
      }
      if (typeof data?.response !== 'string' || !data.response.trim()) {
        throw new Error('The AI service returned no response text.')
      }

      setProviderStatus({
        tone: data.generation_provider === 'ollama_local' ? 'success' : 'neutral',
        label: `Last response: ${getProviderLabel(
          data.generation_provider,
          data.answer_method,
          requestScope,
        )}`,
      })
      const hits = data.retrieval_context?.hits || []
      const embeddingProviders = [...new Set(
        hits
          .map((hit) => hit?.metadata?.embedding_provider)
          .filter((provider) => typeof provider === 'string'),
      )]
      setMessages((current) => [...current, createMessage('assistant', data.response, {
        generationProvider: data.generation_provider,
        answerMethod: data.answer_method,
        answerStatus: data.answer_status,
        answerCitations: normalizeAnswerCitations(data.answer_citations),
        translationProvider: data.translation_provider,
        evidence: data.retrieval_context?.evidence || null,
        embeddingProviders,
        knowledgeScope: requestScope,
        selectedFilename: requestSelectedFilename,
      })])
    } catch (requestError) {
      setProviderStatus({
        tone: 'error',
        label: 'Last request failed',
      })
      setError(requestError instanceof Error
        ? `The assistant could not respond. Check the backend and configured AI provider, then try again. ${requestError.message}`
        : 'The assistant could not respond. Check the backend and configured AI provider, then try again.')
      setQuery(messageText)
    } finally {
      setLoading(false)
    }
  }

  const startNewConversation = () => {
    try {
      const nextSessionId = createSessionId()
      if (!nextSessionId) {
        throw new Error('A secure new conversation ID could not be generated.')
      }
      globalThis.sessionStorage.setItem(SESSION_STORAGE_KEY, nextSessionId)
      setSessionId(nextSessionId)
      setMessages([])
      setQuery('')
      setError('')
    } catch (resetError) {
      setError(resetError instanceof Error
        ? resetError.message
        : 'A new conversation could not be started.')
    }
  }

  const requestIncidentReview = async (event) => {
    event.preventDefault()
    const incidentText = incidentContext.trim()
    if (!incidentText || incidentReviewLoading) return
    if (knowledgeScope === 'selected_document' && !selectedDocumentId) {
      setIncidentReviewError('Select an indexed document, or switch to General conversation.')
      return
    }

    const reviewSessionId = createSessionId()
    if (!reviewSessionId) {
      setIncidentReviewError('A secure incident review session could not be initialized.')
      return
    }

    setIncidentReviewLoading(true)
    setIncidentReviewError('')
    setIncidentReview(null)
    const requestScope = knowledgeScope
    const requestSelectedDocumentId = selectedDocumentId
    const requestSelectedFilename = requestScope === 'selected_document'
      ? documents.find((document) => document.document_id === requestSelectedDocumentId)?.filename || ''
      : ''
    const reviewQuery = (
      'Assess this incident and recommend an operational priority. Only recommend '
      + 'a priority when the available evidence supports one. Incident context:\n'
      + incidentText
    )

    try {
      const result = await fetch(apiUrl('/chat'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(createChatRequestPayload(
          reviewQuery,
          reviewSessionId,
          requestScope,
          requestSelectedDocumentId,
        )),
      })
      const data = await result.json().catch(() => null)
      if (!result.ok) {
        throw new Error(data?.detail || `Incident review failed with status ${result.status}.`)
      }
      if (typeof data?.response !== 'string' || !data.response.trim()) {
        throw new Error('The AI service returned no incident review text.')
      }

      setProviderStatus({
        tone: data.generation_provider === 'ollama_local' ? 'success' : 'neutral',
        label: `Last response: ${getProviderLabel(
          data.generation_provider,
          data.answer_method,
          requestScope,
        )}`,
      })
      const hits = data.retrieval_context?.hits || []
      setIncidentReview({
        response: data.response,
        generationProvider: data.generation_provider,
        answerMethod: data.answer_method,
        answerStatus: data.answer_status,
        answerCitations: normalizeAnswerCitations(data.answer_citations),
        translationProvider: data.translation_provider,
        evidence: data.retrieval_context?.evidence || null,
        knowledgeScope: requestScope,
        selectedFilename: requestSelectedFilename,
        embeddingProviders: [...new Set(
          hits
            .map((hit) => hit?.metadata?.embedding_provider)
            .filter((provider) => typeof provider === 'string'),
        )],
        recommendation: extractPriority(data.response),
      })
    } catch (requestError) {
      setProviderStatus({
        tone: 'error',
        label: 'Last request failed',
      })
      setIncidentReviewError(requestError instanceof Error
        ? `The review could not be completed. Check the backend and configured AI provider. ${requestError.message}`
        : 'The review could not be completed. Check the backend and configured AI provider.')
    } finally {
      setIncidentReviewLoading(false)
    }
  }

  const renderEvidence = (
    evidence,
    embeddingProviders = [],
    scope = 'general',
    showRetrievedCitations = true,
  ) => {
    if (!evidence) return null
    const sources = Array.isArray(evidence.all_sources)
      ? evidence.all_sources.filter((source) => typeof source === 'string')
      : []
    const citations = Array.isArray(evidence.citations) ? evidence.citations : []
    if (scope === 'general' && sources.length === 0 && citations.length === 0) {
      return null
    }

    return (
      <div className="tactical-document-evidence">
        <strong>Retrieved evidence</strong>
        {sources.length > 0
          ? <span>Source: {sources.join(', ')}</span>
          : <span>No relevant document passages were retrieved.</span>}
        <span>{citations.length} retrieved passages · confidence is a heuristic retrieval indicator, not answer accuracy.</span>
        {showRetrievedCitations && citations.length > 0 && (
          <ol className="tactical-citation-list">
            {citations.map((citation, index) => (
              <li key={`${citation.rank || index}-${citation.document || 'source'}`}>
                <span>
                  {citation.document || 'Indexed document'}
                  {citation.page && ` · Page ${citation.page}`}
                  {citation.type && ` · ${citation.type}`}
                </span>
                <p>{citation.snippet}</p>
              </li>
            ))}
          </ol>
        )}
        {embeddingProviders.includes('hash_fallback') && (
          <span>Retrieval uses deterministic hash vectors and keyword matching; hash vectors are not semantic embeddings.</span>
        )}
        {embeddingProviders.includes('sentence_transformers') && (
          <span>Retrieval includes local sentence-transformer embeddings.</span>
        )}
      </div>
    )
  }

  const renderAnswerCitations = (citations, scope = 'general') => {
    if (scope === 'general') return null
    const safeCitations = Array.isArray(citations) ? citations : []

    return (
      <section className="tactical-answer-citations" aria-label="Answer citations">
        <strong>Answer citations</strong>
        {safeCitations.length > 0
          ? (
            <ol>
              {safeCitations.map((citation) => (
                <li key={citation.key}>
                  <details>
                    <summary>
                      {citation.citationId ? `[${citation.citationId}]` : 'Source citation'}
                      {citation.filename && ` · ${citation.filename}`}
                    </summary>
                    <dl>
                      <dt>Source type</dt>
                      <dd>{citation.citationTypeLabel}</dd>
                      {citation.documentId && (
                        <>
                          <dt>Document ID</dt>
                          <dd>{citation.documentId}</dd>
                        </>
                      )}
                      {citation.chunkId && (
                        <>
                          <dt>Chunk ID</dt>
                          <dd>{citation.chunkId}</dd>
                        </>
                      )}
                    </dl>
                    <p>
                      <strong>Supporting excerpt</strong>
                      <br />
                      {citation.snippet || 'No supporting text snippet was provided.'}
                    </p>
                  </details>
                </li>
              ))}
            </ol>
          )
          : <span>No answer citation details were provided.</span>}
      </section>
    )
  }

  const renderGroundedEvidence = (
    evidence,
    embeddingProviders,
    scope,
    answerStatus,
    answerCitations,
  ) => {
    const displayState = getEvidenceDisplayState(scope, answerStatus)
    return (
      <>
        {displayState.safetyNotice && (
          <p className="muted" role="status">{displayState.safetyNotice}</p>
        )}
        {displayState.showRetrievedEvidence && renderEvidence(
          evidence,
          embeddingProviders,
          scope,
          false,
        )}
        {displayState.showAnswerCitations && renderAnswerCitations(
          answerCitations,
          scope,
        )}
      </>
    )
  }

  return (
    <section className="tactical-copilot panel" aria-labelledby="tactical-copilot-title">
      <header className="tactical-page-header">
        <div>
          <span className="eyebrow">DISASTER INTELLIGENCE ASSISTANT</span>
          <h1 id="tactical-copilot-title">Tactical Copilot</h1>
          <p>AI-powered disaster intelligence and assistance.</p>
        </div>
        <div className="tactical-page-header-actions">
          <span
            className={`tactical-provider-status tactical-provider-status-${providerStatus.tone}`}
            role="status"
            aria-live="polite"
          >
            {providerStatus.label}
          </span>
          <button
            className="inventory-allocation-button"
            type="button"
            onClick={startNewConversation}
            disabled={loading}
          >
            New chat
          </button>
        </div>
      </header>
      <div className="tactical-conversation-workspace">
      <div className="tactical-chat-toolbar">
        <label htmlFor="tactical-copilot-scope">Conversation scope
          <select
            id="tactical-copilot-scope"
            value={knowledgeScope}
            onChange={(event) => setKnowledgeScope(event.target.value)}
          >
            <option value="general">General conversation · no document retrieval</option>
            <option value="selected_document">Selected document</option>
            <option value="all_documents">All documents · explicit search</option>
          </select>
        </label>
      </div>
      {knowledgeScope === 'selected_document' && (
        <label className="tactical-document-selector" htmlFor="tactical-copilot-document">
          Selected document
          <select
            id="tactical-copilot-document"
            value={selectedDocumentId}
            onChange={(event) => setSelectedDocumentId(event.target.value)}
            disabled={documentsLoading}
          >
            <option value="">Choose an indexed document</option>
            {documents.filter((document) => document.status === 'indexed').map((document) => (
              <option value={document.document_id} key={document.document_id}>{document.filename}</option>
            ))}
          </select>
        </label>
      )}
      {selectedDocument && (
        <p className="tactical-scope-note">
          Responses are scoped to {selectedDocument.filename}; retrieved sources are shown with each answer.
        </p>
      )}
      {knowledgeScope === 'all_documents' && (
        <p className="tactical-scope-note">
          All indexed documents will be searched because you explicitly selected this scope.
        </p>
      )}
      {knowledgeScope === 'general' && (
        <p className="tactical-scope-note">
          General conversation does not search uploaded documents.
        </p>
      )}

      <div
        className="tactical-chat-history"
        role="log"
        aria-label="Tactical Copilot conversation"
        aria-live="polite"
        aria-relevant="additions"
      >
        {messages.length === 0
          ? <div className="tactical-empty-state">
            <span className="tactical-empty-state-icon" aria-hidden="true">✦</span>
            <h2>Tactical Copilot</h2>
            <p>Your AI-powered assistant for disaster intelligence, emergency planning, document analysis, and general knowledge.</p>
            <div className="tactical-suggested-prompts" aria-label="Suggested prompts">
              {SUGGESTED_PROMPTS.map((prompt) => (
                <button
                  type="button"
                  key={prompt}
                  onClick={() => {
                    setQuery(prompt)
                    queryInputRef.current?.focus()
                  }}
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
          : messages.map((message) => (
          <article
            className={`tactical-chat-message tactical-chat-message-${message.role}`}
            key={message.id}
          >
            <strong>{message.role === 'user' ? 'You' : 'Tactical Copilot'}</strong>
            {message.role === 'assistant'
              ? <AssistantMarkdown>{message.content}</AssistantMarkdown>
              : <p>{message.content}</p>}
            {message.role === 'assistant' && !message.isWelcome && (
              <div className="tactical-response-provenance">
                <AnswerStatus
                  scope={message.knowledgeScope}
                  status={message.answerStatus}
                />
                <span>Scope: {scopeLabel(message.knowledgeScope, message.selectedFilename)}</span>
                <span>
                  Generation: {getProviderLabel(
                    message.generationProvider,
                    message.answerMethod,
                    message.knowledgeScope,
                  )}
                </span>
                <span>Translation: {message.translationProvider || 'not reported'}</span>
              </div>
            )}
            {message.role === 'assistant' && renderGroundedEvidence(
              message.evidence,
              message.embeddingProviders,
              message.knowledgeScope,
              message.answerStatus,
              message.answerCitations,
            )}
          </article>
        ))}
        {loading && (
          <div className="tactical-chat-loading" role="status">
            <span className="tactical-loading-dots" aria-hidden="true">•••</span>
            Tactical Copilot is responding...
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {error && (
        <div className="tactical-chat-error" role="alert">
          <span>{error}</span>
          <button type="button" onClick={() => setError('')} aria-label="Dismiss chat error">×</button>
        </div>
      )}
      <form className="tactical-copilot-composer" onSubmit={sendMessage}>
        <label htmlFor="tactical-copilot-query">Message Tactical Copilot</label>
        <textarea
          ref={queryInputRef}
          id="tactical-copilot-query"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey
              && !event.isComposing && !event.nativeEvent?.isComposing) {
              event.preventDefault()
              void sendMessage()
            }
          }}
          maxLength={10000}
          rows={3}
          placeholder="Ask a question, discuss an incident, or follow up..."
          disabled={loading}
        />
        <div className="tactical-composer-actions">
          <span>Enter to send · Shift+Enter for a new line</span>
          <button
            className="inventory-allocation-button"
            type="submit"
            disabled={loading || !query.trim() || !sessionId
              || (knowledgeScope === 'selected_document' && !selectedDocumentId)}
          >
            Send
          </button>
        </div>
      </form>
      </div>

      <section className="tactical-document-workspace" aria-labelledby="tactical-document-title">
        <div className="panel-header">
          <div>
            <span className="eyebrow">OPTIONAL KNOWLEDGE BASE</span>
            <h3 id="tactical-document-title">Upload and index a document</h3>
          </div>
        </div>
        <p className="recommendation-copy">TXT and text-based PDF files are extracted, chunked, and indexed for document-scoped chat. Scanned PDFs without selectable text are not OCR-processed.</p>
        <form className="tactical-copilot-form" onSubmit={uploadDocument}>
          <label htmlFor="tactical-document-file">TXT or PDF file
            <input
              id="tactical-document-file"
              type="file"
              accept=".txt,.pdf,text/plain,application/pdf"
              onChange={(event) => {
                setSelectedFile(event.currentTarget.files?.[0] || null)
                setUploadError('')
                setUploadStatus(null)
              }}
              disabled={uploading}
            />
          </label>
          <button className="inventory-allocation-button" type="submit" disabled={!selectedFile || uploading}>
            {uploading ? 'Processing and indexing...' : 'Upload and index'}
          </button>
        </form>
        {uploadError && <span className="inventory-feedback inventory-feedback-error" role="alert">{uploadError}</span>}
        {uploadStatus && <span
          className={`inventory-feedback tactical-upload-status-${documentStatusTone(uploadStatus.status)}`}
          role="status"
        >
          {uploadStatus.filename}: {documentStatusLabel(uploadStatus.status)}
          {uploadStatus.status === 'indexed' && ` · ${uploadStatus.chunks_indexed} chunks · ${getStorageBackendLabel(uploadStatus.storage_backend)} · ${uploadStatus.embedding_provider === 'sentence_transformers' ? 'BGE embeddings' : 'deterministic hash-vector fallback (not semantic embeddings)'}`}
          {uploadStatus.status === 'duplicate' && (
            <>
              {' · Existing indexed document: '}
              {uploadStatus.duplicate_of_filename}
              {' · ID '}
              <code>{uploadStatus.duplicate_of_document_id}</code>
              {' · no new chunks were added'}
            </>
          )}
        </span>}
        <div className="tactical-document-list">
          <strong>Document processing status</strong>
          {documentsLoading && <span className="muted" role="status">Loading document statuses...</span>}
          {documentsError && <span className="inventory-feedback inventory-feedback-error" role="alert">{documentsError}</span>}
          {!documentsLoading && !documentsError && documents.length === 0 && <span className="muted">No uploaded documents are indexed yet.</span>}
          {!documentsLoading && !documentsError && groupDocumentStatuses(documents).map((group) => (
            <section className="tactical-document-status-group" key={group.filename}>
              <strong>
                {group.filename} · {group.records.length} upload attempt{group.records.length === 1 ? '' : 's'}
              </strong>
              <ul>
                {group.records.map((document) => (
                  <li key={document.document_id}>
                    <span className={`tactical-document-status tactical-document-status-${documentStatusTone(document.status)}`}>
                      {documentStatusLabel(document.status)}
                    </span>
                    <span>Upload ID: <code>{document.document_id}</code></span>
                    {document.status === 'indexed' && (
                      <span>{document.chunks_indexed} chunks indexed</span>
                    )}
                    {document.status === 'duplicate' && (
                      <span>
                        Matches {document.duplicate_of_filename || 'an indexed document'}
                        {' · '}
                        {document.duplicate_of_status || 'status unknown'}
                        {document.duplicate_of_document_id && (
                          <> · Existing ID: <code>{document.duplicate_of_document_id}</code></>
                        )}
                      </span>
                    )}
                    {document.status === 'failed' && document.error && (
                      <span className="tactical-document-status-error">{document.error}</span>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      </section>

      <section className="tactical-incident-review" aria-labelledby="tactical-incident-review-title">
        <div>
          <span className="eyebrow">SEPARATE OPERATOR WORKFLOW</span>
          <h3 id="tactical-incident-review-title">Incident review and priority handoff</h3>
        </div>
        <p className="tactical-copilot-disclaimer">
          Submit an incident here for an explicit advisory priority review. A priority is
          transferred to Team Deployment only after you approve it below.
        </p>
        <form className="tactical-copilot-form" onSubmit={requestIncidentReview}>
          <label htmlFor="tactical-incident-context">Incident context
            <textarea
              id="tactical-incident-context"
              value={incidentContext}
              onChange={(event) => setIncidentContext(event.target.value)}
              maxLength={10000}
              rows={4}
              placeholder="Describe the incident for an operator-reviewed priority assessment."
              disabled={incidentReviewLoading}
            />
          </label>
          <button
            className="inventory-allocation-button"
            type="submit"
            disabled={incidentReviewLoading || !incidentContext.trim()
              || (knowledgeScope === 'selected_document' && !selectedDocumentId)}
          >
            {incidentReviewLoading ? 'Reviewing incident...' : 'Request incident review'}
          </button>
        </form>
        {incidentReviewError && (
          <span className="inventory-feedback inventory-feedback-error" role="alert">{incidentReviewError}</span>
        )}
        {incidentReviewLoading && <span className="muted" role="status">Waiting for the incident review response...</span>}
        {incidentReview && !incidentReviewLoading && (
          <div className="tactical-copilot-response" aria-live="polite">
            <strong>Incident review · advisory</strong>
            <span>
              <AnswerStatus
                scope={incidentReview.knowledgeScope}
                status={incidentReview.answerStatus}
              />
              {' · '}Scope: {scopeLabel(
                incidentReview.knowledgeScope,
                incidentReview.selectedFilename,
              )}
              {' · '}Generation: {getProviderLabel(
                incidentReview.generationProvider,
                incidentReview.answerMethod,
                incidentReview.knowledgeScope,
              )}
              {' · '}Translation: {incidentReview.translationProvider || 'not reported'}
            </span>
            <p>{incidentReview.response}</p>
            {renderGroundedEvidence(
              incidentReview.evidence,
              incidentReview.embeddingProviders,
              incidentReview.knowledgeScope,
              incidentReview.answerStatus,
              incidentReview.answerCitations,
            )}
          </div>
        )}
        {incidentReview && !incidentReview.recommendation && !incidentReviewLoading && (
          <span className="muted" role="status">
            No explicit supported priority was returned, so there is no recommendation to approve.
          </span>
        )}
        {incidentReview?.recommendation && !incidentReviewLoading && (
          <div className="tactical-copilot-approval">
            <div>
              <span className="eyebrow">PROPOSED PRIORITY</span>
              <strong>{incidentReview.recommendation.label}</strong>
            </div>
            <button
              className="inventory-allocation-button"
              type="button"
              onClick={() => onApproveRecommendation?.({
                priority: incidentReview.recommendation.priority,
              })}
              disabled={approvalDisabled || !onApproveRecommendation}
            >
              Approve for operator review
            </button>
          </div>
        )}
        <p className="tactical-copilot-footer">
          Approval only transfers priority to Team Deployment. It does not create a mission.
        </p>
      </section>
    </section>
  )
}
