import React from 'react'
import {
  UploadCloud,
  Trash2,
  ChevronsLeft,
  X,
  FileText,
  Layers,
  FolderOpen,
  Check,
  MoreHorizontal,
} from 'lucide-react'
import ConnectionWidget from './ConnectionWidget.jsx'

/**
 * Presentational sidebar body: header, integrations widget, live ingestion
 * queue, dropzone, and the recent-uploads list. All state/data is passed in
 * by the Sidebar container; this component holds none of its own.
 */
export default function SidebarContent({
  dropRef,
  error,
  onUpload,
  docs,
  loading,
  refresh,
  iconFor,
  labelFor,
  remove,
  onClose,
  isMobile,
  sourceBadge,
  uploadQueue,
  setUploadQueue,
  setExplorerOpen,
  selectedDocs,
  toggleDocSelection,
}) {
  const displayedDocs = docs.slice(0, 5)

  return (
    <>
      <div className="flex items-center justify-between mb-6 px-1 pt-1">
        <div className="flex items-center gap-3 text-white font-bold tracking-tight">
          <div className="w-8 h-8 rounded-lg bg-accent/20 border border-accent/30 flex items-center justify-center shadow-glow">
            <Layers size={18} strokeWidth={2} className="text-accent" />
          </div>
          <span className="text-sm uppercase tracking-wider text-zinc-100">Dashboard</span>
        </div>
        {!isMobile && (
          <button
            onClick={() => window.dispatchEvent(new Event('sidebar:collapse'))}
            className="p-1.5 rounded-md text-zinc-500 hover:text-white hover:bg-white/5 transition-colors"
            title="Collapse sidebar"
          >
            <ChevronsLeft size={16} strokeWidth={1.5} />
          </button>
        )}
        {isMobile && (
          <button onClick={onClose} className="p-1.5 rounded-md text-zinc-500 hover:text-white hover:bg-white/5 transition-colors">
            <X size={18} strokeWidth={1.5} />
          </button>
        )}
      </div>

      <ConnectionWidget />

      {/* Live Processing Queue */}
      {uploadQueue.length > 0 && (
        <div className="mb-6 space-y-2">
          <div className="flex items-center justify-between px-1 mb-1.5">
             <span className="text-[9px] font-bold text-zinc-500 uppercase tracking-wider">Ingestion Stream</span>
             <button onClick={() => setUploadQueue([])} className="text-[9px] text-zinc-600 hover:text-zinc-400 transition-colors">Clear</button>
          </div>
          {uploadQueue.map((item, idx) => {
            const isDone = item.stages?.embedded
            const isError = item.status === 'ERROR'
            return (
              <div key={item.doc_id || idx} className={`p-2 rounded-lg bg-surface/40 border flex flex-col gap-1.5 ${isError ? 'border-red-500/20 bg-red-500/5' : 'border-white/5'}`}>
                <div className="flex items-center gap-2">
                  {isError ? <X size={12} strokeWidth={1.5} className="text-red-400" /> : <FileText size={12} strokeWidth={1.5} className={isDone ? "text-emerald-400" : "text-zinc-500"} />}
                  <span className={`text-[11px] font-medium truncate flex-1 ${isError ? 'text-red-300' : 'text-zinc-300'}`}>{item.name}</span>
                  {isDone && <Check size={12} strokeWidth={1.5} className="text-emerald-400" />}
                </div>

                {/* Pipeline Stages Visualization */}
                <div className="flex items-center gap-1 opacity-80">
                   <div className={`h-0.5 flex-1 rounded-full transition-all duration-500 ${isError ? 'bg-red-500/30' : (item.stages?.normalized ? 'bg-indigo-500' : 'bg-zinc-800')}`} />
                   <div className={`h-0.5 flex-1 rounded-full transition-all duration-500 ${isError ? 'bg-red-500/30' : (item.stages?.extracted ? 'bg-purple-500' : (item.stages?.normalized ? 'bg-zinc-700 animate-pulse' : 'bg-zinc-800'))}`} />
                   <div className={`h-0.5 flex-1 rounded-full transition-all duration-500 ${isError ? 'bg-red-500/30' : (item.stages?.embedded ? 'bg-emerald-500' : (item.stages?.extracted ? 'bg-zinc-700 animate-pulse' : 'bg-zinc-800'))}`} />
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* Dropzone - Dense */}
      <div
        ref={dropRef}
        className="mb-6 relative group rounded-lg border border-dashed border-zinc-800 bg-surface/20 hover:bg-accent/5 hover:border-accent/30 transition-all duration-300 overflow-hidden"
      >
        <div className="flex flex-col items-center justify-center py-4 px-2 text-center cursor-pointer">
          <div className="w-8 h-8 rounded-lg bg-surface border border-white/5 flex items-center justify-center mb-2 group-hover:scale-110 group-hover:border-accent/20 transition-all">
            <UploadCloud size={16} strokeWidth={1.5} className="text-zinc-500 group-hover:text-accent transition-colors" />
          </div>
          <p className="text-[11px] font-medium text-zinc-400 group-hover:text-zinc-200 transition-colors">Click or drop to ingest</p>
          <input type="file" multiple className="absolute inset-0 opacity-0 cursor-pointer" onChange={onUpload} />
        </div>
        {error && <div className="absolute bottom-0 left-0 right-0 bg-red-500/20 border-t border-red-500/30 p-1 text-[9px] text-red-400 text-center font-bold tracking-wide uppercase">{error}</div>}
      </div>

      <div className="flex items-center justify-between px-1 mb-2 mt-2">
        <div className="text-[10px] font-bold text-zinc-500 uppercase tracking-widest flex items-center gap-1.5">
          <FolderOpen size={10} strokeWidth={1.5} />
          <span>Recent Uploads</span>
        </div>
        <div className="flex items-center gap-2">
           {docs.length > 5 && (
             <button
               onClick={() => setExplorerOpen(true)}
               className="text-[9px] text-zinc-500 hover:text-white transition-colors uppercase font-bold flex items-center gap-1"
             >
               View All <MoreHorizontal size={10} />
             </button>
           )}
           <button onClick={refresh} className="text-[9px] text-sidebar-accent hover:text-white transition-colors">
             Sync
           </button>
        </div>
      </div>

      {/* Docs List - Dense */}
      <div className="flex-1 overflow-y-auto min-h-0 -mx-2 px-2 scrollbar-thin scrollbar-thumb-zinc-800/80">
        {loading && <div className="text-center py-8 text-[10px] text-zinc-600 animate-pulse">Syncing...</div>}
        {!loading && docs.length === 0 && (
          <div className="text-center py-8 opacity-40">
            <p className="text-[10px] text-zinc-600">Repository empty.</p>
          </div>
        )}
        <ul className="space-y-0.5 pb-4">
          {displayedDocs.map((doc) => {
            const name = labelFor(doc)
            const icon = iconFor(name, doc.mime)
            const badge = sourceBadge(doc)
            const isSelected = selectedDocs.some((item) => item.doc_id === doc.doc_id)
            return (
              <li
                key={doc.doc_id}
                className={`group relative flex items-center justify-between p-2 rounded-lg border transition-all duration-200 cursor-pointer hover:shadow-lg ${
                  isSelected
                    ? 'bg-accent/10 border-accent/30 shadow-glow'
                    : 'border-transparent hover:bg-zinc-800/80 hover:border-zinc-700/80 hover:translate-x-1'
                }`}
              >
                <button
                  className="flex items-center gap-3 flex-1 min-w-0 text-left"
                  onClick={() => toggleDocSelection(doc)}
                  onDoubleClick={() => window.open(`/ui/open/${doc.doc_id}`, '_blank', 'noopener,noreferrer')}
                  title={isSelected ? 'Remove from chat scope' : 'Add to chat scope'}
                >
                  <div className="relative opacity-70 group-hover:opacity-100 transition-opacity scale-100 group-hover:scale-110 duration-200">
                    {icon}
                    {isSelected && (
                      <span className="absolute -right-1 -bottom-1 flex h-3 w-3 items-center justify-center rounded-full bg-accent text-black">
                        <Check size={8} strokeWidth={3} />
                      </span>
                    )}
                  </div>
                  <div className="truncate flex-1">
                    <div className="flex flex-col">
                      <span className="truncate text-[13px] font-medium text-zinc-400 group-hover:text-white transition-colors">{name}</span>
                      {badge && (
                        <div className="mt-0.5">
                          <span className={`inline-flex items-center gap-1 text-[8px] font-bold px-1 py-0 rounded uppercase tracking-tighter ${badge.color}`}>
                            {badge.icon} {badge.label}
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                </button>
                <button
                  onClick={(e) => { e.stopPropagation(); remove(doc) }}
                  className="p-1 rounded opacity-0 group-hover:opacity-100 hover:bg-red-500/10 hover:text-red-400 text-zinc-600 transition-all scale-90 group-hover:scale-100"
                  title="Delete"
                >
                  <Trash2 size={13} strokeWidth={1.5} />
                </button>
              </li>
            )
          })}
        </ul>
      </div>
    </>
  )
}
