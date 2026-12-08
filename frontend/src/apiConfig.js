export const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8000'

export function resolveApiBaseUrl(configuredValue) {
  if (typeof configuredValue !== 'string' || !configuredValue.trim()) {
    return DEFAULT_API_BASE_URL
  }
  return configuredValue.trim().replace(/\/+$/, '')
}

const viteEnvironment = import.meta.env || {}
export const API_BASE_URL = resolveApiBaseUrl(viteEnvironment.VITE_API_BASE_URL)

export function apiUrl(path) {
  return `${API_BASE_URL}/${String(path).replace(/^\/+/, '')}`
}
