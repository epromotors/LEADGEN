import React, { useMemo, useState } from 'react'
import {
  Play, Pause, Square, RotateCcw, Eye, Download, Trash2, Search,
  Clock, CheckCircle2, AlertCircle, RefreshCw, Layers, ShieldCheck
} from 'lucide-react'

const PAGE_SIZE = 10

function formatRelativeTime(iso) {
  if (!iso) return '—'
  try {
    const dt = new Date(iso)
    const diffMs = Date.now() - dt.getTime()
    const mins = Math.floor(diffMs / 60000)
    if (mins < 1) return 'Just now'
    if (mins < 60) return `${mins}m ago`
    const hrs = Math.floor(mins / 60)
    if (hrs < 24) return `${hrs}h ago`
    const days = Math.floor(hrs / 24)
    if (days < 7) return `${days}d ago`
    return dt.toLocaleDateString()
  } catch {
    return '—'
  }
}

function StatusBadge({ status }) {
  const map = {
    running: {
      label: 'Running',
      cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
      spin: true,
    },
    paused: {
      label: 'Paused',
      cls: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
    },
    pending: {
      label: 'Ready',
      cls: 'bg-slate-700/60 text-slate-200 border-slate-600/70',
    },
    cancelled: {
      label: 'Stopped',
      cls: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
    },
    completed: {
      label: 'Completed',
      cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
    },
    failed: {
      label: 'Failed',
      cls: 'bg-red-500/15 text-red-300 border-red-500/30',
    },
  }
  const cfg = map[status] || map.pending
  return (
    <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-semibold border ${cfg.cls}`}>
      {cfg.spin ? <RefreshCw size={10} className="animate-spin" /> : null}
      {cfg.label}
    </span>
  )
}

export default function BatchesTable({
  jobs,
  selectedJobId,
  onSelectJob,
  onRunJob,
  onPauseJob,
  onResumeJob,
  onStopJob,
  onRestartJob,
  onDeleteJob,
  onExportCsv,
}) {
  const [statusFilter, setStatusFilter] = useState('all')
  const [searchTerm, setSearchTerm] = useState('')
  const [page, setPage] = useState(1)
  const [openExportId, setOpenExportId] = useState(null)

  // Identify which batch was run most recently (non-pending or most recently updated/started)
  const lastRunJobId = useMemo(() => {
    const candidates = jobs.filter(
      (j) =>
        j.status !== 'pending' ||
        (j.stats?.combinations_searched || 0) > 0 ||
        Boolean(j.started_at)
    )
    if (candidates.length === 0) return null
    const sorted = [...candidates].sort((a, b) => {
      const ta = a.updated_at || a.started_at || a.created_at || ''
      const tb = b.updated_at || b.started_at || b.created_at || ''
      return tb.localeCompare(ta)
    })
    return sorted[0]?.job_id || null
  }, [jobs])

  const counts = useMemo(() => {
    const c = { all: jobs.length, active: 0, pending: 0, cancelled: 0, completed: 0 }
    for (const j of jobs) {
      if (j.status === 'running' || j.status === 'paused') c.active++
      else if (j.status === 'pending') c.pending++
      else if (j.status === 'cancelled' || j.status === 'failed') c.cancelled++
      else if (j.status === 'completed') c.completed++
    }
    return c
  }, [jobs])

  const filteredJobs = useMemo(() => {
    const q = searchTerm.trim().toLowerCase()
    return jobs.filter((j) => {
      if (statusFilter === 'active' && j.status !== 'running' && j.status !== 'paused') return false
      if (statusFilter === 'pending' && j.status !== 'pending') return false
      if (statusFilter === 'cancelled' && j.status !== 'cancelled' && j.status !== 'failed') return false
      if (statusFilter === 'completed' && j.status !== 'completed') return false
      if (q) {
        const hay = `${j.batch_name || ''} ${j.job_id || ''} ${(j.keywords_preview || []).join(' ')} ${(j.locations_preview || []).join(' ')}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [jobs, statusFilter, searchTerm])

  const totalPages = Math.max(1, Math.ceil(filteredJobs.length / PAGE_SIZE))
  const safePage = Math.min(page, totalPages)
  const pagedJobs = filteredJobs.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE)

  return (
    <div className="rounded-xl bg-slate-950/70 border border-slate-800 overflow-hidden">
      {/* ── Table Header & Filters ────────────────────────────────────────── */}
      <div className="p-4 border-b border-slate-800/90 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex items-center gap-2 flex-wrap">
          <Layers size={16} className="text-blue-400" />
          <h3 className="text-sm font-bold text-white mr-2">
            Scraper Batches & History
          </h3>
          {[
            { id: 'all', label: `All (${counts.all})` },
            { id: 'active', label: `Active (${counts.active})` },
            { id: 'pending', label: `Ready (${counts.pending})` },
            { id: 'cancelled', label: `Stopped (${counts.cancelled})` },
            { id: 'completed', label: `Completed (${counts.completed})` },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                setStatusFilter(tab.id)
                setPage(1)
              }}
              className={`text-[11px] px-2.5 py-1 rounded-lg border transition-colors cursor-pointer ${
                statusFilter === tab.id
                  ? 'bg-blue-600/20 text-blue-300 border-blue-500/40 font-semibold'
                  : 'bg-slate-900 text-slate-400 border-slate-800 hover:text-slate-200'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="relative w-full lg:w-64">
          <Search size={13} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => {
              setSearchTerm(e.target.value)
              setPage(1)
            }}
            placeholder="Search batch, ID, keyword…"
            className="w-full pl-8 pr-3 py-1.5 text-xs bg-slate-900 border border-slate-800 rounded-lg text-slate-200 placeholder-slate-500 focus:outline-none focus:border-blue-500"
          />
        </div>
      </div>

      {/* ── Table Body ────────────────────────────────────────────────────── */}
      {pagedJobs.length === 0 ? (
        <div className="p-8 text-center text-xs text-slate-400">
          No batches match your filter. Upload keywords & locations or click <strong>Create Batches</strong> above.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs text-slate-300">
            <thead className="bg-slate-900/90 text-slate-400 uppercase text-[10px] tracking-wider border-b border-slate-800">
              <tr>
                <th className="py-2.5 px-3.5">Batch</th>
                <th className="py-2.5 px-3">Status</th>
                <th className="py-2.5 px-3">Keywords & Locations</th>
                <th className="py-2.5 px-3 min-w-[165px]">Combinations Progress</th>
                <th className="py-2.5 px-3">Results Scraped</th>
                <th className="py-2.5 px-3.5 text-right">Controls</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {pagedJobs.map((job) => {
                const isSelected = job.job_id === selectedJobId
                const isLastRun = job.job_id === lastRunJobId
                const totalCombos = job.effective_budget || job.total_combinations || 0
                const offset = job.is_batch_mode ? 0 : (job.batch_offset || 0)
                const curRelative = Math.max(0, (job.current_combination_idx || 0) - offset)
                const searchedCount = job.is_batch_mode
                  ? curRelative
                  : Math.max(curRelative, job.stats?.combinations_searched || 0)
                const pct = totalCombos > 0 ? Math.min(100, Math.round((searchedCount / totalCombos) * 100)) : 0
                const canResumeStopped =
                  (job.status === 'cancelled' || job.status === 'failed') &&
                  searchedCount < totalCombos
                const leadsCount = job.discovered_leads_count ?? 0
                const emailsCount = job.stats?.emails_extracted ?? 0
                const targetSites = job.stats?.outdated_or_dead_found ?? 0

                return (
                  <tr
                    key={job.job_id}
                    onClick={() => onSelectJob(job.job_id)}
                    className={`transition-colors cursor-pointer ${
                      isSelected
                        ? 'bg-blue-950/35 hover:bg-blue-950/45'
                        : 'hover:bg-slate-900/60'
                    }`}
                  >
                    {/* Batch Name + Last Run Tag */}
                    <td className="py-3 px-3.5">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-bold text-white">
                          {job.batch_name || job.job_id}
                        </span>
                        {isLastRun && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 font-semibold">
                            Last Run
                          </span>
                        )}
                      </div>
                      <div className="text-[10px] text-slate-500 font-mono mt-0.5 flex items-center gap-2">
                        <span>{job.job_id}</span>
                        <span>•</span>
                        <span title={job.updated_at || job.created_at}>
                          {formatRelativeTime(job.updated_at || job.created_at)}
                        </span>
                      </div>
                    </td>

                    {/* Status */}
                    <td className="py-3 px-3">
                      <StatusBadge status={job.status} />
                    </td>

                    {/* Keywords & Locations Count in Batch */}
                    <td className="py-3 px-3">
                      <div className="font-semibold text-slate-200">
                        {(job.keyword_count || 0).toLocaleString()} kw · {(job.location_count || 0).toLocaleString()} loc
                      </div>
                      {job.keywords_preview && job.keywords_preview.length > 0 && (
                        <div className="text-[10px] text-slate-400 truncate max-w-[200px]" title={job.keywords_preview.join(', ')}>
                          {job.keywords_preview.slice(0, 2).join(', ')}
                          {job.keyword_count > 2 ? ` +${job.keyword_count - 2}` : ''}
                        </div>
                      )}
                    </td>

                    {/* Combinations Progress */}
                    <td className="py-3 px-3">
                      <div className="flex items-center justify-between text-[11px] mb-1">
                        <span className="font-mono text-slate-200 font-semibold">
                          {searchedCount.toLocaleString()} / {totalCombos.toLocaleString()}
                        </span>
                        <span className="text-slate-400 font-mono">{pct}%</span>
                      </div>
                      <div className="h-1.5 w-full bg-slate-800 rounded-full overflow-hidden">
                        <div
                          className={`h-full rounded-full transition-all duration-300 ${
                            job.status === 'completed'
                              ? 'bg-emerald-500'
                              : job.status === 'cancelled'
                              ? 'bg-rose-500'
                              : job.status === 'paused'
                              ? 'bg-blue-400'
                              : 'bg-gradient-to-r from-blue-500 to-emerald-400'
                          }`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </td>

                    {/* Results Scraped */}
                    <td className="py-3 px-3">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-bold text-white tabular-nums">
                          {leadsCount.toLocaleString()}
                        </span>
                        <span className="text-[11px] text-slate-400">leads</span>
                      </div>
                      <div className="text-[10px] text-slate-400">
                        {targetSites} target · <span className="text-emerald-400">{emailsCount} emails</span>
                      </div>
                    </td>

                    {/* Controls */}
                    <td
                      className="py-3 px-3.5 text-right"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="inline-flex items-center justify-end gap-1.5 flex-wrap">
                        {job.status === 'pending' && (
                          <button
                            type="button"
                            onClick={() => onRunJob(job.job_id)}
                            className="px-2.5 py-1 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-[11px] font-semibold inline-flex items-center gap-1 shadow-sm cursor-pointer"
                            title="Run this batch"
                          >
                            <Play size={11} /> Run
                          </button>
                        )}

                        {job.status === 'running' && (
                          <>
                            <button
                              type="button"
                              onClick={() => onPauseJob(job.job_id)}
                              className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-amber-400 border border-slate-700 text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                              title="Pause temporarily"
                            >
                              <Pause size={11} /> Pause
                            </button>
                            <button
                              type="button"
                              onClick={() => onStopJob(job.job_id)}
                              className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-rose-900/50 text-rose-400 border border-slate-700 text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                              title="Stop batch (can resume or restart later)"
                            >
                              <Square size={11} /> Stop
                            </button>
                          </>
                        )}

                        {job.status === 'paused' && (
                          <>
                            <button
                              type="button"
                              onClick={() => onResumeJob(job.job_id)}
                              className="px-2.5 py-1 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                              title="Resume from paused position"
                            >
                              <Play size={11} /> Resume
                            </button>
                            <button
                              type="button"
                              onClick={() => onStopJob(job.job_id)}
                              className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-rose-900/50 text-rose-400 border border-slate-700 text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                              title="Stop batch"
                            >
                              <Square size={11} /> Stop
                            </button>
                            <button
                              type="button"
                              onClick={() => onRestartJob(job.job_id)}
                              className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                              title="Restart fresh from combination #1"
                            >
                              <RotateCcw size={11} /> Fresh
                            </button>
                          </>
                        )}

                        {canResumeStopped && (
                          <button
                            type="button"
                            onClick={() => onResumeJob(job.job_id)}
                            className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                            title={`Resume where stopped (combo ${searchedCount + 1})`}
                          >
                            <Play size={11} /> Resume
                          </button>
                        )}

                        {(job.status === 'cancelled' || job.status === 'completed' || job.status === 'failed') && (
                          <button
                            type="button"
                            onClick={() => onRestartJob(job.job_id)}
                            className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                            title="Restart batch fresh from combination #1"
                          >
                            <RotateCcw size={11} /> Fresh
                          </button>
                        )}

                        <button
                          type="button"
                          onClick={() => onSelectJob(job.job_id)}
                          className={`px-2 py-1 rounded-lg border text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer ${
                            isSelected
                              ? 'bg-blue-600/20 text-blue-300 border-blue-500/40'
                              : 'bg-slate-800 hover:bg-slate-700 text-slate-300 border-slate-700'
                          }`}
                          title="Inspect batch keywords & scraped table"
                        >
                          <Eye size={11} /> View
                        </button>

                        <div className="relative">
                          <button
                            type="button"
                            onClick={() =>
                              setOpenExportId(openExportId === job.job_id ? null : job.job_id)
                            }
                            className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-emerald-400 border border-slate-700 text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                            title="Export batch CSV"
                          >
                            <Download size={11} /> CSV
                          </button>
                          {openExportId === job.job_id && (
                            <div
                              className="absolute right-0 mt-1 w-40 rounded-lg bg-slate-900 border border-slate-700 shadow-xl z-20 py-1 text-left"
                              onMouseLeave={() => setOpenExportId(null)}
                            >
                              <button
                                type="button"
                                onClick={() => {
                                  onExportCsv(job.job_id, 'leadgen', false)
                                  setOpenExportId(null)
                                }}
                                className="w-full px-3 py-1.5 text-[11px] text-slate-200 hover:bg-slate-800 flex items-center gap-2 cursor-pointer"
                              >
                                <Download size={11} className="text-emerald-400" /> Full CSV
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  onExportCsv(job.job_id, 'leadgen', true)
                                  setOpenExportId(null)
                                }}
                                className="w-full px-3 py-1.5 text-[11px] text-emerald-300 hover:bg-slate-800 flex items-center gap-2 cursor-pointer"
                              >
                                <ShieldCheck size={11} /> Sendable Only
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  onExportCsv(job.job_id, 'simple', false)
                                  setOpenExportId(null)
                                }}
                                className="w-full px-3 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 flex items-center gap-2 cursor-pointer"
                              >
                                <Download size={11} /> 3-Column CSV
                              </button>
                            </div>
                          )}
                        </div>

                        {job.status !== 'running' && (
                          <button
                            type="button"
                            onClick={() => onDeleteJob(job.job_id)}
                            className="p-1.5 rounded-lg bg-slate-900 hover:bg-rose-950/60 text-slate-500 hover:text-rose-400 border border-slate-800 transition-colors cursor-pointer"
                            title="Remove batch from list (already imported leads stay in DB)"
                          >
                            <Trash2 size={12} />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* ── Pagination ────────────────────────────────────────────────────── */}
      {totalPages > 1 && (
        <div className="px-4 py-2.5 border-t border-slate-800/80 flex items-center justify-between text-xs text-slate-400">
          <span>
            Showing {(safePage - 1) * PAGE_SIZE + 1}–{Math.min(filteredJobs.length, safePage * PAGE_SIZE)} of {filteredJobs.length} batches
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={safePage <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 disabled:opacity-40 hover:bg-slate-800 cursor-pointer"
            >
              Prev
            </button>
            <span className="font-mono">
              {safePage} / {totalPages}
            </span>
            <button
              type="button"
              disabled={safePage >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 disabled:opacity-40 hover:bg-slate-800 cursor-pointer"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
