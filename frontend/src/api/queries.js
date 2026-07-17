import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client.js'

// Centralized query keys so invalidation stays consistent across components.
export const queryKeys = {
  health: ['health'],
  docs: (limit) => ['docs', limit],
  dashboardStats: ['dashboard', 'stats'],
  activity: (filter) => ['dashboard', 'activity', filter],
  jobStatus: (jobId) => ['job', jobId],
  docStatus: (docId) => ['doc-status', docId],
}

/**
 * Backend health. Polled in the background; failures surface as `isError`
 * rather than throwing, so the indicator can degrade gracefully.
 */
export function useHealth({ refetchInterval = 20_000 } = {}) {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: () => api.health(),
    refetchInterval,
    staleTime: 5_000,
  })
}

/** Document list for the sidebar / file explorer. */
export function useDocs(limit = 200, options = {}) {
  return useQuery({
    queryKey: queryKeys.docs(limit),
    queryFn: () => api.listDocs(limit),
    ...options,
  })
}

/** Dashboard KPI deck (replaces MetricsDeck's manual 15s setInterval). */
export function useDashboardStats({ refetchInterval = 15_000 } = {}) {
  return useQuery({
    queryKey: queryKeys.dashboardStats,
    queryFn: () => api.get('/api/dashboard/stats'),
    refetchInterval,
  })
}

/** Activity feed (replaces ActivityFeed's manual 5s setInterval). */
export function useActivity(filter = 'all', { refetchInterval = 5_000 } = {}) {
  return useQuery({
    queryKey: queryKeys.activity(filter),
    queryFn: () => api.get(`/api/dashboard/activity?limit=100&filter=${filter}`),
    refetchInterval,
  })
}

/**
 * Poll a single job until it reaches a terminal state, then stop polling.
 * Pass `enabled: false` (or a null jobId) to disable.
 */
export function useJobStatus(jobId, { enabled = true } = {}) {
  return useQuery({
    queryKey: queryKeys.jobStatus(jobId),
    queryFn: () => api.jobStatus(jobId),
    enabled: Boolean(jobId) && enabled,
    refetchInterval: (query) => {
      const state = query.state.data?.status || query.state.data?.state
      const terminal = state === 'OK' || state === 'DONE' || state === 'FAILED' || state === 'ERROR'
      return terminal ? false : 2_000
    },
  })
}

/** Delete a document and refresh the cached doc list. */
export function useDeleteDoc() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (docId) => api.deleteDoc(docId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['docs'] })
      qc.invalidateQueries({ queryKey: queryKeys.dashboardStats })
    },
  })
}
