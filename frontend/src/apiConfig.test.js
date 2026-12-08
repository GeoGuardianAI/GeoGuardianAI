import assert from 'node:assert/strict'
import test from 'node:test'

import {
  API_BASE_URL,
  DEFAULT_API_BASE_URL,
  apiUrl,
  resolveApiBaseUrl,
} from './apiConfig.js'

test('API base URL defaults to the local backend', () => {
  assert.equal(resolveApiBaseUrl(undefined), DEFAULT_API_BASE_URL)
  assert.equal(apiUrl('/health'), `${API_BASE_URL}/health`)
})

test('API base URL uses configured Vite value and removes trailing slashes', () => {
  assert.equal(
    resolveApiBaseUrl('https://api.example.test/'),
    'https://api.example.test',
  )
})
