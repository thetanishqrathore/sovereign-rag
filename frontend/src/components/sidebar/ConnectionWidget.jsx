import React, { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Terminal, Copy, Check, Webhook } from 'lucide-react'

/**
 * Collapsible panel exposing the OpenAI-compatible chat base URL and the
 * ingest webhook endpoint, with click-to-copy. Self-contained / stateless
 * aside from local expand + copied-feedback state.
 */
export default function ConnectionWidget() {
  const [expanded, setExpanded] = useState(false)
  const [copied, setCopied] = useState(null)

  const copy = (text, key) => {
    navigator.clipboard.writeText(text)
    setCopied(key)
    setTimeout(() => setCopied(null), 2000)
  }

  // Infer base URL from current window
  const baseUrl = window.location.origin

  return (
    <div className="mb-4 rounded-lg border border-border/50 bg-card-bg/30 overflow-hidden">
      <button
        onClick={() => setExpanded(!expanded)}
        className="w-full flex items-center justify-between p-2.5 hover:bg-white/5 transition-colors"
      >
        <div className="flex items-center gap-2 text-xs font-medium text-zinc-400">
          <Terminal size={14} strokeWidth={1.5} className="text-sidebar-accent" />
          <span>Integrations</span>
        </div>
        <div className={`text-[9px] px-1.5 py-0.5 rounded-full border ${expanded ? 'bg-accent/10 text-accent border-accent/20' : 'bg-surface text-zinc-500 border-white/5'}`}>
          {expanded ? 'Hide' : 'Connect'}
        </div>
      </button>

      <AnimatePresence>
        {expanded && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            className="border-t border-border/50 bg-black/20"
          >
            <div className="p-2 space-y-2">
              <div>
                <div className="flex items-center justify-between text-[9px] text-zinc-500 mb-1">
                  <span>Chat Base URL (OpenAI)</span>
                  {copied === 'chat' && <span className="text-green-400 flex items-center gap-1"><Check size={10} strokeWidth={1.5}/> Copied</span>}
                </div>
                <div
                  onClick={() => copy(`${baseUrl}/v1`, 'chat')}
                  className="flex items-center justify-between p-1.5 rounded bg-app-bg border border-white/5 cursor-pointer hover:border-accent/30 group"
                >
                  <code className="text-[9px] text-zinc-300 truncate font-mono">{baseUrl}/v1</code>
                  <Copy size={12} strokeWidth={1.5} className="text-zinc-600 group-hover:text-accent" />
                </div>
              </div>

              <div>
                <div className="flex items-center justify-between text-[9px] text-zinc-500 mb-1">
                  <span>Ingest URL (Webhook)</span>
                  {copied === 'ingest' && <span className="text-green-400 flex items-center gap-1"><Check size={10} strokeWidth={1.5}/> Copied</span>}
                </div>
                <div
                  onClick={() => copy(`${baseUrl}/ingest/url`, 'ingest')}
                  className="flex items-center justify-between p-1.5 rounded bg-app-bg border border-white/5 cursor-pointer hover:border-accent/30 group"
                >
                  <code className="text-[9px] text-zinc-300 truncate font-mono">POST /ingest/url</code>
                  <Webhook size={12} strokeWidth={1.5} className="text-zinc-600 group-hover:text-accent" />
                </div>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
