import React, { useEffect, useMemo, useState } from 'react'
import {
  Play, Pause, Square, RotateCcw, Download, ShieldCheck, AlertTriangle,
  RefreshCw, Search, X, FileText, Globe, ListChecks, Table as TableIcon
} from 'lucide-react'
import { getDiscoveryJobResults } from '../../api/client'

export default function BatchInspectorPanel({
  jobSummary,
  onClose,
  onRunJob,
  onPauseJob,
  onResumeJob,
  onStopJob,
  onRestartJob,
  onExportCsv,
}) {
  const [activeTab, setActiveTab] = useState('results')
  const [resultsData, setResultsData] = useState(null)
  const [loadingResults, setLoadingResults] = useState(false)
  const [page, setPage] = useState(1)
  const [searchInput, setSearchInput] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [leadFilter, setLeadFilter] = useState('all')
  const [scopeFilter, setScopeFilter] = useState('')

  const pageSize = 25

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedSearch(searchInput)
      setPage(1)
    }, 250)
    return () => clearTimeout(t)
  }, [searchInput])

  // Reset pagination when switching batch
  useEffect(() => {
    setPage(1)
    setSearchInput('')
    setDebouncedSearch('')
    setLeadFilter('all')
    setScopeFilter('')
  }, [jobSummary?.job_id])

  // Fetch paginated results whenever job changes or active job progresses
  useEffect(() => {
    if (!jobSummary?.job_id) return
    let cancelled = false
    setLoadingResults(true)
    getDiscoveryJobResults(jobSummary.job_id, {
      page,
      page_size: pageSize,
      search: debouncedSearch,
      lead_filter: leadFilter,
    })
      .then((res) => {
        if (!cancelled) setResultsData(res.data)
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLoadingResults(false)
      })
    return () => {
      cancelled = true
    }
  }, [
    jobSummary?.job_id,
    jobSummary?.current_combination_idx,
    jobSummary?.discovered_leads_count,
    jobSummary?.status,
    page,
    debouncedSearch,
    leadFilter,
  ])

  const filteredScopeKeywords = useMemo(() => {
    const kws = resultsData?.keywords || []
    const q = scopeFilter.trim().toLowerCase()
    return q ? kws.filter((k) => k.toLowerCase().includes(q)) : kws
  }, [resultsData?.keywords, scopeFilter])

  const filteredScopeLocations = useMemo(() => {
    const locs = resultsData?.locations || []
    const q = scopeFilter.trim().toLowerCase()
    return q ? locs.filter((l) => l.toLowerCase().includes(q)) : locs
  }, [resultsData?.locations, scopeFilter])

  const filteredCombinations = useMemo(() => {
    const combos = resultsData?.combinations || []
    const q = scopeFilter.trim().toLowerCase()
    return q
      ? combos.filter(
          (c) =>
            c.keyword.toLowerCase().includes(q) || c.location.toLowerCase().includes(q)
        )
      : combos
  }, [resultsData?.combinations, scopeFilter])

  if (!jobSummary) return null

  const totalCombos = jobSummary.effective_budget || jobSummary.total_combinations || 0
  const offset = jobSummary.is_batch_mode ? 0 : (jobSummary.batch_offset || 0)
  const curRelative = Math.max(0, (jobSummary.current_combination_idx || 0) - offset)
  const searchedCount = jobSummary.is_batch_mode
    ? curRelative
    : Math.max(curRelative, jobSummary.stats?.combinations_searched || 0)
  const pct = totalCombos > 0 ? Math.min(100, Math.round((searchedCount / totalCombos) * 100)) : 0
  const canResumeStopped =
    (jobSummary.status === 'cancelled' || jobSummary.status === 'failed') &&
    searchedCount < totalCombos

  const leads = resultsData?.leads || []
  const leadsTotal = resultsData?.leads_total ?? jobSummary.discovered_leads_count ?? 0
  const totalPages = Math.max(1, Math.ceil(leadsTotal / pageSize))

  return (
    <div className="p-5 rounded-xl bg-slate-950/90 border border-slate-800 space-y-4">
      {/* ── Batch Inspector Header ────────────────────────────────────────── */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 pb-3 border-b border-slate-800">
        <div className="flex items-center gap-3">
          <div className="p-2 rounded-lg bg-slate-800 text-blue-400">
            <RefreshCw
              size={18}
              className={jobSummary.status === 'running' ? 'animate-spin' : ''}
            />
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-sm font-bold text-white">
                {jobSummary.batch_name || jobSummary.job_id}
              </span>
              <span className="text-[11px] font-mono text-slate-500">{jobSummary.job_id}</span>
              <span
                className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded border ${
                  jobSummary.status === 'running'
                    ? 'bg-amber-500/10 text-amber-400 border-amber-500/30'
                    : jobSummary.status === 'completed'
                    ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30'
                    : jobSummary.status === 'paused'
                    ? 'bg-blue-500/10 text-blue-400 border-blue-500/30'
                    : jobSummary.status === 'pending'
                    ? 'bg-slate-800 text-slate-300 border-slate-700'
                    : 'bg-rose-500/10 text-rose-400 border-rose-500/30'
                }`}
              >
                {jobSummary.status === 'cancelled' ? 'stopped' : jobSummary.status}
              </span>
            </div>
            <div className="text-[11px] text-slate-400 mt-0.5">
              {(jobSummary.keyword_count || 0).toLocaleString()} keywords ·{' '}
              {(jobSummary.location_count || 0).toLocaleString()} locations ·{' '}
              Progress: {searchedCount.toLocaleString()} / {totalCombos.toLocaleString()} combinations
            </div>
          </div>
        </div>

        {/* Batch Controls */}
        <div className="flex items-center gap-2 flex-wrap">
          {jobSummary.status === 'pending' && (
            <button
              type="button"
              onClick={() => onRunJob(jobSummary.job_id)}
              className="px-3 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold flex items-center gap-1.5 cursor-pointer"
            >
              <Play size={13} /> Run Batch
            </button>
          )}
          {jobSummary.status === 'running' && (
            <button
              type="button"
              onClick={() => onPauseJob(jobSummary.job_id)}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-amber-400 text-xs font-semibold flex items-center gap-1.5 border border-slate-700 cursor-pointer"
            >
              <Pause size={13} /> Pause
            </button>
          )}
          {(jobSummary.status === 'paused' || canResumeStopped) && (
            <button
              type="button"
              onClick={() => onResumeJob(jobSummary.job_id)}
              className="px-3 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold flex items-center gap-1.5 shadow cursor-pointer"
            >
              <Play size={13} /> Resume Where Stopped
            </button>
          )}
          {(jobSummary.status === 'running' || jobSummary.status === 'paused') && (
            <button
              type="button"
              onClick={() => onStopJob(jobSummary.job_id)}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-rose-900/50 text-rose-400 text-xs font-semibold flex items-center gap-1.5 border border-slate-700 cursor-pointer"
            >
              <Square size={13} /> Stop
            </button>
          )}
          {jobSummary.status !== 'running' && jobSummary.status !== 'pending' && (
            <button
              type="button"
              onClick={() => onRestartJob(jobSummary.job_id)}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold flex items-center gap-1.5 border border-slate-700 cursor-pointer"
            >
              <RotateCcw size={13} /> Restart Fresh
            </button>
          )}
          <button
            type="button"
            onClick={() => onExportCsv(jobSummary.job_id, 'leadgen', false)}
            className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-emerald-400 text-xs font-semibold flex items-center gap-1.5 border border-slate-700 cursor-pointer"
          >
            <Download size={13} /> Full CSV
          </button>
          <button
            type="button"
            onClick={() => onExportCsv(jobSummary.job_id, 'leadgen', true)}
            className="px-2.5 py-1.5 rounded-lg bg-emerald-950/40 hover:bg-emerald-900/40 text-emerald-300 text-xs font-semibold flex items-center gap-1.5 border border-emerald-800/60 cursor-pointer"
          >
            <ShieldCheck size={13} /> Sendable CSV
          </button>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-slate-400 hover:text-white border border-slate-800 cursor-pointer"
            title="Close inspector"
          >
            <X size={14} />
          </button>
        </div>
      </div>

      {/* ── Progress Bar ──────────────────────────────────────────────────── */}
      <div>
        <div className="flex justify-between text-xs text-slate-400 mb-1.5">
          <span>Batch Execution Progress</span>
          <span className="font-semibold text-slate-200">
            {pct}% ({searchedCount.toLocaleString()} / {totalCombos.toLocaleString()})
          </span>
        </div>
        <div className="h-2 w-full bg-slate-800 rounded-full overflow-hidden">
          <div
            className="h-full bg-gradient-to-r from-blue-500 to-emerald-500 rounded-full transition-all duration-300"
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>

      {/* ── Statistics Tiles ──────────────────────────────────────────────── */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
        <div className="p-3 rounded-lg bg-slate-900 border border-slate-800/80">
          <span className="text-[10px] uppercase font-bold text-slate-400 block mb-0.5">Searched</span>
          <span className="text-base font-bold text-white">{jobSummary.stats?.combinations_searched || 0}</span>
        </div>
        <div className="p-3 rounded-lg bg-slate-900 border border-slate-800/80">
          <span className="text-[10px] uppercase font-bold text-slate-400 block mb-0.5">Businesses Found</span>
          <span className="text-base font-bold text-white">{jobSummary.stats?.businesses_discovered || 0}</span>
        </div>
        <div className="p-3 rounded-lg bg-slate-900 border border-slate-800/80">
          <span className="text-[10px] uppercase font-bold text-amber-400 block mb-0.5">Target Sites</span>
          <span className="text-base font-bold text-amber-300">{jobSummary.stats?.outdated_or_dead_found || 0}</span>
        </div>
        <div className="p-3 rounded-lg bg-slate-900 border border-slate-800/80">
          <span className="text-[10px] uppercase font-bold text-slate-400 block mb-0.5">Skipped Modern</span>
          <span className="text-base font-bold text-slate-300">{jobSummary.stats?.modern_skipped || 0}</span>
        </div>
        <div className="p-3 rounded-lg bg-slate-900 border border-slate-800/80">
          <span className="text-[10px] uppercase font-bold text-emerald-400 block mb-0.5">Emails Extracted</span>
          <span className="text-base font-bold text-emerald-300">{jobSummary.stats?.emails_extracted || 0}</span>
        </div>
      </div>

      {/* ── Tabs ──────────────────────────────────────────────────────────── */}
      <div className="flex items-center gap-2 border-b border-slate-800 pb-2">
        {[
          {
            id: 'results',
            label: `Scraped Results (${(jobSummary.discovered_leads_count ?? 0).toLocaleString()})`,
            icon: TableIcon,
          },
          {
            id: 'scope',
            label: `Keywords & Locations (${jobSummary.keyword_count || 0} kw · ${jobSummary.location_count || 0} loc)`,
            icon: FileText,
          },
          {
            id: 'combos',
            label: `Combinations Queue (${totalCombos.toLocaleString()})`,
            icon: ListChecks,
          },
        ].map((t) => {
          const Icon = t.icon
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer ${
                activeTab === t.id
                  ? 'bg-blue-600/20 text-blue-300 border border-blue-500/40'
                  : 'text-slate-400 hover:text-white hover:bg-slate-900'
              }`}
            >
              <Icon size={13} />
              {t.label}
            </button>
          )
        })}
      </div>

      {/* ── Tab 1: Paginated Scraped Results Table ────────────────────────── */}
      {activeTab === 'results' && (
        <div className="space-y-3">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 flex-wrap">
              {[
                { id: 'all', label: 'All' },
                { id: 'sendable', label: 'Sendable' },
                { id: 'quarantined', label: 'Quarantined' },
                { id: 'outdated', label: 'Outdated Site' },
                { id: 'dead', label: 'Dead Site' },
              ].map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => {
                    setLeadFilter(f.id)
                    setPage(1)
                  }}
                  className={`text-[11px] px-2.5 py-1 rounded-lg border cursor-pointer ${
                    leadFilter === f.id
                      ? 'bg-slate-800 text-white border-slate-600 font-semibold'
                      : 'bg-slate-900/70 text-slate-400 border-slate-800 hover:text-slate-200'
                  }`}
                >
                  {f.label}
                </button>
              ))}
            </div>

            <div className="relative w-full sm:w-64">
              <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search scraped leads, keyword…"
                className="w-full pl-8 pr-3 py-1.5 text-xs bg-slate-900 border border-slate-800 rounded-lg text-slate-200 placeholder-slate-500 focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

          <div className="max-h-80 overflow-y-auto rounded-lg border border-slate-800 bg-slate-900/60">
            {loadingResults && leads.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400">Loading batch results…</div>
            ) : leads.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400">
                No scraped leads recorded for this filter yet.
              </div>
            ) : (
              <table className="w-full text-left text-xs text-slate-300">
                <thead className="bg-slate-800/80 text-slate-400 uppercase text-[10px] sticky top-0">
                  <tr>
                    <th className="p-2.5">Business Name</th>
                    <th className="p-2.5">Email</th>
                    <th className="p-2.5">Website</th>
                    <th className="p-2.5">Keyword / Location</th>
                    <th className="p-2.5">Classification</th>
                    <th className="p-2.5">Association</th>
                    <th className="p-2.5">Source</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {leads.map((lead, idx) => (
                    <tr key={`${lead.email}-${idx}`} className="hover:bg-slate-800/40">
                      <td className="p-2.5 font-medium text-white">{lead.business_name}</td>
                      <td className="p-2.5 font-mono text-[11px]">
                        <div className="flex items-center gap-1.5">
                          <span className={lead.is_quarantined ? 'text-amber-300' : 'text-blue-400'}>
                            {lead.email}
                          </span>
                          {lead.is_quarantined && (
                            <AlertTriangle
                              size={12}
                              className="text-amber-400 shrink-0"
                              title={lead.quarantine_reason || lead.email_association_reason || 'Quarantined'}
                            />
                          )}
                        </div>
                      </td>
                      <td className="p-2.5 truncate max-w-[150px]">
                        {lead.website ? (
                          <a
                            href={lead.website}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-slate-300 hover:text-white underline truncate block"
                          >
                            {lead.website}
                          </a>
                        ) : (
                          <span className="text-slate-500 italic">No Website</span>
                        )}
                      </td>
                      <td className="p-2.5 text-[11px] text-slate-400">
                        {lead.matched_keyword ? (
                          <div>
                            <div className="text-slate-200 truncate max-w-[140px]">{lead.matched_keyword}</div>
                            <div className="text-[10px] text-slate-500 truncate max-w-[140px]">{lead.matched_location}</div>
                          </div>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="p-2.5">
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-semibold border ${
                            lead.site_classification === 'outdated_website'
                              ? 'bg-amber-500/10 text-amber-400 border-amber-500/30'
                              : lead.site_classification === 'dead_website'
                              ? 'bg-rose-500/10 text-rose-400 border-rose-500/30'
                              : 'bg-slate-800 text-slate-400 border-slate-700'
                          }`}
                          title={lead.site_classification_reason}
                        >
                          {lead.site_classification?.replace('_', ' ')}
                        </span>
                      </td>
                      <td className="p-2.5">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
                            lead.email_business_association_status === 'matched' ||
                            lead.email_business_association_status === 'approved'
                              ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30'
                              : lead.email_business_association_status === 'external_domain_review'
                              ? 'bg-purple-500/10 text-purple-300 border-purple-500/30'
                              : 'bg-amber-500/10 text-amber-400 border-amber-500/30'
                          }`}
                        >
                          {lead.email_business_association_status === 'matched'
                            ? 'Matched'
                            : lead.email_business_association_status === 'approved'
                            ? 'Approved'
                            : lead.email_business_association_status === 'external_domain_review'
                            ? 'Review'
                            : 'Unverified'}
                        </span>
                      </td>
                      <td className="p-2.5 text-[11px] text-slate-400 font-mono">
                        {lead.source}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          {totalPages > 1 && (
            <div className="flex items-center justify-between text-xs text-slate-400">
              <span>
                Showing {(page - 1) * pageSize + 1}–{Math.min(leadsTotal, page * pageSize)} of{' '}
                {leadsTotal.toLocaleString()} results
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 disabled:opacity-40 cursor-pointer"
                >
                  Prev
                </button>
                <span className="font-mono">
                  {page} / {totalPages}
                </span>
                <button
                  type="button"
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 disabled:opacity-40 cursor-pointer"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* ── Tab 2: Keywords & Locations in This Batch ─────────────────────── */}
      {activeTab === 'scope' && (
        <div className="space-y-3">
          <div className="relative w-full sm:w-72">
            <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              value={scopeFilter}
              onChange={(e) => setScopeFilter(e.target.value)}
              placeholder="Filter batch keywords or locations…"
              className="w-full pl-8 pr-3 py-1.5 text-xs bg-slate-900 border border-slate-800 rounded-lg text-slate-200 placeholder-slate-500 focus:outline-none focus:border-blue-500"
            />
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="p-3 rounded-lg bg-slate-900/70 border border-slate-800">
              <div className="text-xs font-semibold text-blue-300 mb-2 flex items-center gap-1.5">
                <FileText size={13} /> Keywords in Batch ({filteredScopeKeywords.length})
              </div>
              <div className="max-h-48 overflow-y-auto flex flex-wrap gap-1.5">
                {filteredScopeKeywords.slice(0, 120).map((kw, i) => (
                  <span
                    key={i}
                    className="px-2 py-0.5 rounded-full text-[11px] bg-blue-500/10 text-blue-300 border border-blue-500/20"
                  >
                    {kw}
                  </span>
                ))}
                {filteredScopeKeywords.length > 120 && (
                  <span className="text-[11px] text-slate-400 p-1">
                    …and {filteredScopeKeywords.length - 120} more
                  </span>
                )}
              </div>
            </div>

            <div className="p-3 rounded-lg bg-slate-900/70 border border-slate-800">
              <div className="text-xs font-semibold text-emerald-300 mb-2 flex items-center gap-1.5">
                <Globe size={13} /> Locations in Batch ({filteredScopeLocations.length})
              </div>
              <div className="max-h-48 overflow-y-auto flex flex-wrap gap-1.5">
                {filteredScopeLocations.slice(0, 120).map((loc, i) => (
                  <span
                    key={i}
                    className="px-2 py-0.5 rounded-full text-[11px] bg-emerald-500/10 text-emerald-300 border border-emerald-500/20"
                  >
                    {loc}
                  </span>
                ))}
                {filteredScopeLocations.length > 120 && (
                  <span className="text-[11px] text-slate-400 p-1">
                    …and {filteredScopeLocations.length - 120} more
                  </span>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ── Tab 3: Combinations Queue ─────────────────────────────────────── */}
      {activeTab === 'combos' && (
        <div className="space-y-3">
          <div className="relative w-full sm:w-72">
            <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              value={scopeFilter}
              onChange={(e) => setScopeFilter(e.target.value)}
              placeholder="Filter combinations…"
              className="w-full pl-8 pr-3 py-1.5 text-xs bg-slate-900 border border-slate-800 rounded-lg text-slate-200 placeholder-slate-500 focus:outline-none focus:border-blue-500"
            />
          </div>
          <div className="max-h-72 overflow-y-auto rounded-lg border border-slate-800 bg-slate-900/60">
            <table className="w-full text-left text-xs text-slate-300">
              <thead className="bg-slate-800/80 text-slate-400 uppercase text-[10px] sticky top-0">
                <tr>
                  <th className="p-2.5 w-12">#</th>
                  <th className="p-2.5">Keyword</th>
                  <th className="p-2.5">Location</th>
                  <th className="p-2.5 w-28">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {filteredCombinations.slice(0, 200).map((c) => (
                  <tr key={c.index} className="hover:bg-slate-800/30">
                    <td className="p-2 font-mono text-slate-500">{c.index}</td>
                    <td className="p-2 font-medium text-slate-200">{c.keyword}</td>
                    <td className="p-2 text-slate-300">{c.location}</td>
                    <td className="p-2">
                      {c.status === 'searched' ? (
                        <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-400 border border-emerald-500/30 font-semibold">
                          ✓ Searched
                        </span>
                      ) : (
                        <span className="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
                          Pending
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
