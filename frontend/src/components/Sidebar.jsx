import React, { useContext, useEffect, useState, useRef } from 'react'
import { AppContext } from '../App.jsx'
import { api } from '../api/client.js'
import { useDocs, useHealth } from '../api/queries.js'
import {
  File,
  FileText,
  FileImage,
  FileCode,
  Globe,
  Zap,
} from 'lucide-react'
import { motion } from 'framer-motion'
import FileExplorer from './FileExplorer.jsx'
import SidebarContent from './sidebar/SidebarContent.jsx'

export default function Sidebar({
  onCollapse,
  isMobile = false,
  onClose,
}) {
  const {
    selectedDocs,
    setSelectedDocs,
    setActiveScopeId,
    setBackendHealthy,
    setPrefillText,
    pushToast,
    resetCounter,
  } = useContext(AppContext)

  // Server state lives in React Query: docs are fetched + cached here, and
  // `refresh` is just a refetch. Health is background-polled by useHealth.
  const { data: docsData, isLoading: loading, refetch } = useDocs(200)
  const docs = docsData?.docs || []
  const refresh = refetch
  const { data: health, isError: healthError } = useHealth()

  const [, setUploading] = useState(false)
  const [error, setError] = useState('')
  const [, setNotice] = useState('')
  const [uploadQueue, setUploadQueue] = useState([])
  const [, setJobs] = useState([])
  const dropRef = useRef(null)
  const pollIntervalsRef = useRef(new Set())
  const isMountedRef = useRef(true)
  const [docNames, setDocNames] = useState(() => {
    try { return JSON.parse(localStorage.getItem('docNames') || '{}') } catch { return {} }
  })

  // File Explorer State
  const [explorerOpen, setExplorerOpen] = useState(false)

  // Reflect health-query state into the app-wide indicator.
  useEffect(() => {
    setBackendHealthy(!healthError && Boolean(health?.ok))
  }, [health, healthError, setBackendHealthy])

  // Clear all in-flight pollers when the sidebar unmounts so we don't keep
  // calling the API after the user navigates away or signs out.
  useEffect(() => {
    isMountedRef.current = true
    return () => {
      isMountedRef.current = false
      for (const iv of pollIntervalsRef.current) clearInterval(iv)
      pollIntervalsRef.current.clear()
    }
  }, [])

  function labelFor(doc) {
    const name = (doc.uri || '').split('/').pop() || doc.doc_id
    return docNames[doc.doc_id] || name
  }

  function iconFor(name = '', mime = '') {
    const n = String(name).toLowerCase()
    const m = String(mime).toLowerCase()
    const has = (e) => n.endsWith(e)
    if (m.includes('pdf') || has('.pdf')) return <FileText size={16} strokeWidth={1.5} className="text-rose-500" />
    if (m.startsWith('image/') || ['.png', '.jpg', '.jpeg', '.gif', '.webp'].some(has))
      return <FileImage size={16} strokeWidth={1.5} className="text-purple-500" />
    if (['.json', '.xml', '.yml'].some(has)) return <FileCode size={16} strokeWidth={1.5} className="text-emerald-500" />
    return <File size={16} strokeWidth={1.5} className="text-zinc-400" />
  }

  // Detect source type for badge
  function sourceBadge(doc) {
    const src = (doc.meta?.source || '').toLowerCase()
    if (src.includes('url') || src.includes('http')) return { label: 'WEB', icon: <Globe size={10} strokeWidth={1.5} />, color: 'text-blue-400 bg-blue-400/10 border border-blue-400/20' }
    if (src.includes('n8n') || src.includes('webhook') || src.includes('zapier')) return { label: 'AUTO', icon: <Zap size={10} strokeWidth={1.5} />, color: 'text-orange-400 bg-orange-400/10 border border-orange-400/20' }
    return null // default manual
  }

  function toggleDocSelection(doc) {
    setSelectedDocs((prev) => {
      const exists = prev.some((item) => item.doc_id === doc.doc_id)
      const next = exists ? prev.filter((item) => item.doc_id !== doc.doc_id) : [...prev, doc]
      setActiveScopeId(next.length ? 'selected' : null)
      return next
    })
  }

  useEffect(() => {
    if (!resetCounter) return
    // Clear in-flight pollers — the docs they were tracking no longer exist.
    for (const iv of pollIntervalsRef.current) clearInterval(iv)
    pollIntervalsRef.current.clear()
    setUploadQueue([])
    setJobs([])
    setNotice('')
    setError('')
    setDocNames(() => { try { localStorage.removeItem('docNames') } catch (_) {
      // Ignore localStorage cleanup failures.
    } return {} })
    refresh()
  }, [resetCounter])

  async function handleFilesJob(filesArr) {
    const files = Array.from(filesArr || [])
    if (!files.length) return
    setUploading(true)
    setError('')
    setNotice('')
    try {
      const res = await api.ingestJob(files)
      if (res?.job_id) {
        setJobs((js) => [{ job_id: res.job_id, status: 'PENDING', progress: 0, startedAt: Date.now() }, ...js])
        const seeds = (res.doc_ids || [])
          .map((doc_id, idx) => ({
            doc_id,
            name: files[idx]?.name || doc_id,
            status: 'QUEUED',
            stages: { normalized: false, extracted: false, embedded: false },
          }))
          .filter((seed) => Boolean(seed.doc_id))
        if (seeds.length) {
          setUploadQueue((q) => [...seeds, ...q].slice(0, 8))
          seeds.forEach((seed) => pollStatus(seed.doc_id))
          const first = seeds[0]
          if (first?.name) setPrefillText(`Summarize "${first.name}"`)
        }
        pollJob(res.job_id)
      } else {
        await refresh()
      }
    } catch (e) {
      setError('Upload failed')
    } finally {
      setUploading(false)
    }
  }

  async function onUpload(e) {
    const files = Array.from(e.target.files || [])
    await handleFilesJob(files)
    e.target.value = ''
  }

  useEffect(() => {
    const el = dropRef.current
    if (!el) return
    const onDrag = (e) => { e.preventDefault(); el.classList.add('border-accent', 'bg-accent/10') }
    const onLeave = (e) => { e.preventDefault(); el.classList.remove('border-accent', 'bg-accent/10') }
    const onDrop = (e) => {
      e.preventDefault()
      el.classList.remove('border-accent', 'bg-accent/10')
      handleFilesJob(e.dataTransfer.files)
    }
    el.addEventListener('dragover', onDrag); el.addEventListener('dragenter', onDrag)
    el.addEventListener('dragleave', onLeave); el.addEventListener('drop', onDrop)
    return () => {
      el.removeEventListener('dragover', onDrag); el.removeEventListener('dragenter', onDrag)
      el.removeEventListener('dragleave', onLeave); el.removeEventListener('drop', onDrop)
    }
  }, [])

  function trackInterval(iv) {
    pollIntervalsRef.current.add(iv)
    return iv
  }

  function stopInterval(iv) {
    clearInterval(iv)
    pollIntervalsRef.current.delete(iv)
  }

  // Per-upload pipeline tracking. Kept imperative: each poller is tied to one
  // upload's lifecycle and updates that row's stages in `uploadQueue`.
  function pollStatus(doc_id) {
    let attempts = 0
    const maxAttempts = 180 // Approx 6 mins at 2s cadence; covers slow high-quality parsing.
    const iv = trackInterval(setInterval(async () => {
      attempts++
      if (!isMountedRef.current) { stopInterval(iv); return }
      try {
        const st = await api.docStatus(doc_id)
        const isError = (st.state || '').includes('FAIL') || (st.state || '').includes('ERROR')

        setUploadQueue((q) =>
          q.map((it) => {
            if (it.doc_id !== doc_id) return it
            return {
              ...it,
              status: isError ? 'ERROR' : it.status,
              stages: { normalized: st.normalized, extracted: st.extracted, embedded: st.embedded },
            }
          }),
        )

        if (isError) {
          stopInterval(iv)
          pushToast(`Processing failed for doc ${doc_id.slice(0, 8)}`, 'error')
        } else if (st.embedded) {
          stopInterval(iv)
          pushToast('Ready to ask: indexing complete', 'info', 3500)
          refresh()
        }
      } catch (_) {
        // Polling is best effort; the next interval can recover.
      }
      if (attempts >= maxAttempts) stopInterval(iv)
    }, 2000))
  }

  function pollJob(job_id) {
    let attempts = 0
    const maxAttempts = 360
    const iv = trackInterval(setInterval(async () => {
      attempts++
      if (!isMountedRef.current) { stopInterval(iv); return }
      try {
        const st = await api.jobStatus(job_id)
        setJobs((arr) =>
          arr.map((j) => (j.job_id === job_id ? { ...j, status: st.status, progress: Number(st.progress || 0) } : j)),
        )
        if (st.status === 'DONE') {
          stopInterval(iv)
          pushToast('Indexing complete', 'info', 3000)
          setJobs((arr) => arr.filter((j) => j.job_id !== job_id))
          refresh()
        }
        if (st.status === 'ERROR') {
          stopInterval(iv)
          setJobs((arr) => arr.filter((j) => j.job_id !== job_id))
        }
      } catch (_) {
        // Polling is best effort; the next interval can recover.
      }
      if (attempts >= maxAttempts) stopInterval(iv)
    }, 2000))
  }

  async function remove(doc) {
    if (!confirm(`Delete ${doc.uri || doc.doc_id}?`)) return
    try { await api.deleteDoc(doc.doc_id); await refresh() } catch (_) {
      // Delete failures are surfaced by the unchanged document list.
    }
  }

  const contentProps = {
    dropRef, error, uploadQueue, setUploadQueue, onUpload, docs, loading, refresh,
    iconFor, labelFor, remove, onClose, isMobile, sourceBadge, setExplorerOpen,
    selectedDocs, toggleDocSelection,
  }

  const wrapperClass = isMobile
    ? 'block fixed inset-0 z-50 bg-black/60 backdrop-blur-sm'
    : 'hidden lg:block shrink-0 h-full'

  return (
    <aside className={wrapperClass}>
      {isMobile && <div className="absolute inset-0" onClick={onClose} />}
      {isMobile ? (
        <motion.div
          className="absolute left-0 top-0 bottom-0 w-[85%] max-w-sm p-4 bg-[#0A0A0A] border-r border-zinc-800 h-full shadow-2xl bg-noise"
          initial={{ x: -20, opacity: 0 }}
          animate={{ x: 0, opacity: 1 }}
          exit={{ x: -20, opacity: 0 }}
          transition={{ type: 'spring', stiffness: 260, damping: 24 }}
        >
          <SidebarContent {...contentProps} />
          <FileExplorer open={explorerOpen} onClose={() => setExplorerOpen(false)} onDelete={remove} />
        </motion.div>
      ) : (
        <AnimatedSidebarShell onCollapse={onCollapse}>
          <div className="p-3 bg-[#080808] border-r border-white/10 h-full min-w-[260px] max-w-[300px] flex flex-col backdrop-blur-xl relative bg-noise">
            <div className="absolute inset-0 bg-gradient-to-b from-white/[0.02] to-transparent pointer-events-none" />
            <div className="relative z-10 h-full flex flex-col">
              <SidebarContent {...contentProps} />
              <FileExplorer open={explorerOpen} onClose={() => setExplorerOpen(false)} onDelete={remove} />
            </div>
          </div>
        </AnimatedSidebarShell>
      )}
    </aside>
  )
}

function AnimatedSidebarShell({ children, onCollapse }) {
  const [animOut, setAnimOut] = useState(false)
  useEffect(() => {
    function onReqCollapse() { setAnimOut(true) }
    window.addEventListener('sidebar:collapse', onReqCollapse)
    return () => window.removeEventListener('sidebar:collapse', onReqCollapse)
  }, [])
  return (
    <motion.div
      initial={{ x: -14, opacity: 0 }}
      animate={animOut ? { x: -24, opacity: 0 } : { x: 0, opacity: 1 }}
      transition={{ type: 'spring', stiffness: 280, damping: 26 }}
      onAnimationComplete={() => { if (animOut) onCollapse?.() }}
      className="h-full"
    >
      {children}
    </motion.div>
  )
}
