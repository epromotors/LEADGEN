import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import {
  Layers, ShieldCheck, ChevronDown, ChevronUp, AlertCircle, RefreshCw
} from 'lucide-react'
import toast from 'react-hot-toast'
import {
  getDiscoveryPresets,
  getDiscoveryProviders,
  uploadDiscoveryTxt,
  previewDiscovery,
  createDiscoveryBatches,
  getDiscoveryJobs,
  getDiscoveryJob,
  runDiscoveryBatch,
  pauseDiscoveryJob,
  resumeDiscoveryJob,
  stopDiscoveryJob,
  restartDiscoveryJob,
  deleteDiscoveryJob,
  downloadDiscoveryExport,
} from '../api/client'
import SourcePoolUploader from './discovery/SourcePoolUploader'
import BatchCreatorBar from './discovery/BatchCreatorBar'
import BatchesTable from './discovery/BatchesTable'
import BatchInspectorPanel from './discovery/BatchInspectorPanel'

export default function BulkImportDiscovery({ onLeadsImported }) {
  const [isOpen, setIsOpen] = useState(true)
  const [keywords, setKeywords] = useState(() => {
    try {
      const saved = localStorage.getItem('leadgen_custom_keywords')
      return saved ? JSON.parse(saved) : []
    } catch {
      return []
    }
  })
  const [locations, setLocations] = useState(() => {
    try {
      const saved = localStorage.getItem('leadgen_custom_locations')
      return saved ? JSON.parse(saved) : []
    } catch {
      return []
    }
  })
  const [keywordsMeta, setKeywordsMeta] = useState(null)
  const [locationsMeta, setLocationsMeta] = useState(null)
  const [mergeMode, setMergeMode] = useState(true)
  const [mode, setMode] = useState('uploaded_only')

  // Batch generator controls
  const [batchSize, setBatchSize] = useState(100)
  const [numBatches, setNumBatches] = useState(5)
  const [onlyUnsearched, setOnlyUnsearched] = useState(true)
  const [pairingOrder, setPairingOrder] = useState('keyword_first')
  const [batchNamePrefix, setBatchNamePrefix] = useState('')
  const [autoCreateOnUpload, setAutoCreateOnUpload] = useState(true)

  const [presets, setPresets] = useState({ keywords: [], locations: [] })
  const [providers, setProviders] = useState({})
  const [preview, setPreview] = useState(null)
  const [allJobs, setAllJobs] = useState([])
  const [selectedJobId, setSelectedJobId] = useState(null)

  const [showProviders, setShowProviders] = useState(false)
  const [creatingBatches, setCreatingBatches] = useState(false)
  const [uploadingKw, setUploadingKw] = useState(false)
  const [uploadingLoc, setUploadingLoc] = useState(false)

  const pollTimerRef = useRef(null)
  const pollInFlightRef = useRef(false)
  const previewAbortRef = useRef(null)

  // ─── Persistence to localStorage ───────────────────────────────────────────
  useEffect(() => {
    try {
      localStorage.setItem('leadgen_custom_keywords', JSON.stringify(keywords))
    } catch {}
  }, [keywords])

  useEffect(() => {
    try {
      localStorage.setItem('leadgen_custom_locations', JSON.stringify(locations))
    } catch {}
  }, [locations])

  const fetchPresetsAndProviders = useCallback(async () => {
    try {
      const [presetsRes, provRes] = await Promise.all([
        getDiscoveryPresets(),
        getDiscoveryProviders(),
      ])
      setPresets(presetsRes.data || { keywords: [], locations: [] })
      setProviders(provRes.data || {})
    } catch {}
  }, [])

  const fetchJobs = useCallback(async (preferredSelectId = null) => {
    try {
      const res = await getDiscoveryJobs()
      const list = Array.isArray(res.data) ? res.data : []
      setAllJobs(list)
      if (preferredSelectId) {
        setSelectedJobId(preferredSelectId)
      } else {
        setSelectedJobId((prev) => {
          if (prev && list.some((j) => j.job_id === prev)) return prev
          const active = list.find((j) => j.status === 'running' || j.status === 'paused')
          return active ? active.job_id : list[0]?.job_id || null
        })
      }
    } catch {}
  }, [])

  useEffect(() => {
    fetchPresetsAndProviders()
    fetchJobs()
    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current)
      if (previewAbortRef.current) previewAbortRef.current.abort()
    }
  }, [fetchPresetsAndProviders, fetchJobs])

  // ─── Recalculate Pool Preview (debounced + abortable) ──────────────────────
  const refreshPreview = useCallback(
    (kwsArg = keywords, locsArg = locations, modeArg = mode, budgetArg = batchSize) => {
      if (previewAbortRef.current) {
        previewAbortRef.current.abort()
      }
      const controller = new AbortController()
      previewAbortRef.current = controller

      previewDiscovery(
        {
          keywords: kwsArg,
          locations: locsArg,
          mode: modeArg,
          custom_budget: Number(budgetArg) || 100,
          batch_offset: 0,
        },
        { signal: controller.signal }
      )
        .then((res) => setPreview(res.data))
        .catch(() => {})
    },
    [keywords, locations, mode, batchSize]
  )

  useEffect(() => {
    const hasCustom = keywords.length > 0 && locations.length > 0
    if (!hasCustom && mode === 'uploaded_only') {
      setPreview(null)
      return
    }
    const timer = setTimeout(() => {
      refreshPreview(keywords, locations, mode, batchSize)
    }, 250)
    return () => clearTimeout(timer)
  }, [keywords, locations, mode, batchSize, presets, refreshPreview])

  // ─── Lightweight Polling for Running Batches ───────────────────────────────
  const runningJobs = useMemo(
    () => allJobs.filter((j) => j.status === 'running'),
    [allJobs]
  )
  const runningIdsKey = runningJobs.map((j) => j.job_id).join(',')

  useEffect(() => {
    if (runningJobs.length === 0) {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
      return
    }

    pollTimerRef.current = setInterval(async () => {
      if (typeof document !== 'undefined' && document.hidden) return
      if (pollInFlightRef.current) return
      pollInFlightRef.current = true
      try {
        const updates = await Promise.all(
          runningJobs.map((rj) => getDiscoveryJob(rj.job_id, true).then((r) => r.data).catch(() => null))
        )
        let anyFinished = false
        const updateMap = new Map()
        for (const u of updates) {
          if (!u) continue
          updateMap.set(u.job_id, u)
          if (u.status === 'completed' || u.status === 'cancelled' || u.status === 'failed') {
            anyFinished = true
            toast.success(`${u.batch_name || u.job_id} ${u.status === 'cancelled' ? 'stopped' : u.status}!`)
          }
        }
        if (updateMap.size > 0) {
          setAllJobs((prev) =>
            prev.map((item) => (updateMap.has(item.job_id) ? updateMap.get(item.job_id) : item))
          )
        }
        if (anyFinished) {
          fetchJobs()
          refreshPreview()
          if (onLeadsImported) onLeadsImported()
        }
      } finally {
        pollInFlightRef.current = false
      }
    }, 2000)

    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }, [runningIdsKey, fetchJobs, refreshPreview, onLeadsImported])

  function mergeLists(existing, incoming) {
    const seen = new Set(existing.map((x) => x.toLowerCase()))
    const merged = [...existing]
    let addedCount = 0
    for (const item of incoming) {
      if (!seen.has(item.toLowerCase())) {
        seen.add(item.toLowerCase())
        merged.push(item)
        addedCount++
      }
    }
    return { merged, addedCount }
  }

  // ─── Batch Creation Helper ─────────────────────────────────────────────────
  async function handleCreateBatches({
    kwsOverride = null,
    locsOverride = null,
    modeOverride = null,
    sizeOverride = null,
    countOverride = null,
    silentIfExhausted = false,
  } = {}) {
    const targetKws = kwsOverride ?? keywords
    const targetLocs = locsOverride ?? locations
    const targetMode = modeOverride ?? mode
    const targetSize = Number(sizeOverride ?? batchSize) || 100
    const targetCount = Number(countOverride ?? numBatches) || 5

    if (targetMode === 'uploaded_only' && (targetKws.length === 0 || targetLocs.length === 0)) {
      if (!silentIfExhausted) {
        toast.error('Please upload both keywords and locations first.')
      }
      return
    }

    setCreatingBatches(true)
    const t = toast.loading(`Creating up to ${targetCount} batch(es) of ${targetSize} combinations…`)
    try {
      const res = await createDiscoveryBatches({
        keywords: targetKws,
        locations: targetLocs,
        mode: targetMode,
        batch_size: targetSize,
        num_batches: targetCount,
        only_unsearched: onlyUnsearched,
        pairing_order: pairingOrder,
        batch_name_prefix: batchNamePrefix.trim() || null,
      })
      const created = res.data?.created_count || 0
      const assigned = res.data?.total_combinations_assigned || 0
      const firstId = res.data?.batches?.[0]?.job_id || null
      toast.success(
        `Created ${created} batch${created > 1 ? 'es' : ''} (${assigned.toLocaleString()} combinations ready to run).`,
        { id: t }
      )
      await fetchJobs(firstId)
      refreshPreview(targetKws, targetLocs, targetMode, targetSize)
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to create batches'
      if (silentIfExhausted) {
        toast.dismiss(t)
      } else {
        toast.error(msg, { id: t })
      }
    } finally {
      setCreatingBatches(false)
    }
  }

  // ─── Upload Handlers ───────────────────────────────────────────────────────
  async function handleFileUpload(e, fileType) {
    const file = e.target.files?.[0]
    if (!file) return

    if (!file.name.toLowerCase().endsWith('.txt')) {
      toast.error('Only .txt text files are accepted.')
      return
    }

    const isKw = fileType === 'keywords'
    if (isKw) setUploadingKw(true)
    else setUploadingLoc(true)

    const t = toast.loading(`Uploading and validating ${file.name}…`)
    try {
      const res = await uploadDiscoveryTxt(file, fileType)
      const data = res.data

      let finalEntries = data.entries
      let addedMsg = ''
      if (mergeMode) {
        const currentList = isKw ? keywords : locations
        if (currentList.length > 0) {
          const { merged, addedCount } = mergeLists(currentList, data.entries)
          finalEntries = merged
          addedMsg = ` (merged ${addedCount} new)`
        }
      }

      toast.success(
        `Parsed ${data.valid_count} valid ${fileType}${addedMsg}. Skipped ${data.ignored_count} blanks/comments and ${data.duplicate_count} duplicates.`,
        { id: t }
      )

      const nextKws = isKw ? finalEntries : keywords
      const nextLocs = isKw ? locations : finalEntries
      const nextMode = mode === 'presets_only' ? 'uploaded_only' : mode

      if (isKw) {
        setKeywords(finalEntries)
        setKeywordsMeta(data)
      } else {
        setLocations(finalEntries)
        setLocationsMeta(data)
      }
      if (mode === 'presets_only') setMode('uploaded_only')

      // Auto-create 5 batches of 100 never-searched combinations when both lists are present
      if (autoCreateOnUpload && nextKws.length > 0 && nextLocs.length > 0) {
        await handleCreateBatches({
          kwsOverride: nextKws,
          locsOverride: nextLocs,
          modeOverride: nextMode,
          sizeOverride: 100,
          countOverride: 5,
          silentIfExhausted: true,
        })
      }
    } catch (err) {
      toast.error(err.response?.data?.detail || 'File validation failed', { id: t })
    } finally {
      if (isKw) setUploadingKw(false)
      else setUploadingLoc(false)
      e.target.value = ''
    }
  }

  // ─── Batch Actions ─────────────────────────────────────────────────────────
  async function handleRunJob(jobId) {
    try {
      const res = await runDiscoveryBatch(jobId)
      setAllJobs((prev) => prev.map((j) => (j.job_id === jobId ? res.data : j)))
      setSelectedJobId(jobId)
      toast.success(`${res.data.batch_name || jobId} started`)
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to start batch')
    }
  }

  async function handlePauseJob(jobId) {
    try {
      const res = await pauseDiscoveryJob(jobId)
      setAllJobs((prev) => prev.map((j) => (j.job_id === jobId ? res.data : j)))
      toast.success('Batch paused')
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to pause batch')
    }
  }

  async function handleResumeJob(jobId) {
    try {
      const res = await resumeDiscoveryJob(jobId)
      setAllJobs((prev) => prev.map((j) => (j.job_id === jobId ? res.data : j)))
      setSelectedJobId(jobId)
      toast.success('Batch resumed from checkpoint')
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to resume batch')
    }
  }

  async function handleStopJob(jobId) {
    if (!confirm('Stop this batch? Progress is saved — you can resume where it stopped or restart fresh later.')) return
    try {
      const res = await stopDiscoveryJob(jobId)
      setAllJobs((prev) => prev.map((j) => (j.job_id === jobId ? res.data : j)))
      toast.success('Batch stopped')
      refreshPreview()
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to stop batch')
    }
  }

  async function handleRestartJob(jobId) {
    if (!confirm('Restart this batch fresh from combination #1? Previous scraped results for this batch entry will be cleared (already imported leads remain in your Leads table).')) return
    try {
      const res = await restartDiscoveryJob(jobId)
      setAllJobs((prev) => prev.map((j) => (j.job_id === jobId ? res.data : j)))
      setSelectedJobId(jobId)
      toast.success('Batch restarted fresh!')
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to restart batch')
    }
  }

  async function handleDeleteJob(jobId) {
    if (!confirm('Remove this batch from the scraper list?')) return
    try {
      await deleteDiscoveryJob(jobId)
      setAllJobs((prev) => prev.filter((j) => j.job_id !== jobId))
      if (selectedJobId === jobId) setSelectedJobId(null)
      toast.success('Batch removed')
      refreshPreview()
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to delete batch')
    }
  }

  const selectedJob = useMemo(
    () => allJobs.find((j) => j.job_id === selectedJobId) || null,
    [allJobs, selectedJobId]
  )

  return (
    <div className="bg-slate-900/90 border border-slate-800 rounded-2xl mb-8 overflow-hidden backdrop-blur-md shadow-2xl transition-all">
      {/* ── Header ───────────────────────────────────────────────────────────── */}
      <div
        className="flex flex-wrap items-center justify-between gap-3 p-5 bg-gradient-to-r from-slate-900 via-slate-800/80 to-slate-900 border-b border-slate-800/80 cursor-pointer"
        onClick={() => setIsOpen(!isOpen)}
      >
        <div className="flex items-center gap-3">
          <div className="p-2.5 rounded-xl bg-blue-500/10 border border-blue-500/20 text-blue-400">
            <Layers size={22} />
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h2 className="text-lg font-bold text-white tracking-wide">
                Scraper Batch Command Center
              </h2>
              <span className="text-xs font-semibold px-2.5 py-0.5 rounded-full bg-blue-500/10 text-blue-400 border border-blue-500/20">
                {allJobs.length} Batches
              </span>
              {runningJobs.length > 0 && (
                <span className="text-xs font-semibold px-2.5 py-0.5 rounded-full bg-amber-500/15 text-amber-300 border border-amber-500/30 flex items-center gap-1.5">
                  <RefreshCw size={11} className="animate-spin" />
                  {runningJobs.length} Running
                </span>
              )}
              {preview?.global_searched_total > 0 && (
                <span className="text-xs font-semibold px-2.5 py-0.5 rounded-full bg-emerald-500/10 text-emerald-300 border border-emerald-500/20">
                  {preview.global_searched_total.toLocaleString()} Combos Scraped All-Time
                </span>
              )}
            </div>
            <p className="text-xs text-slate-400 mt-0.5">
              Upload keywords & locations to auto-create 5 batches of 100 never-searched combinations, or generate custom batch sizes.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              setShowProviders(!showProviders)
            }}
            className="text-xs flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 transition-colors cursor-pointer"
          >
            <ShieldCheck size={14} className="text-emerald-400" />
            Providers & Failover
          </button>
          <div className="text-slate-400 hover:text-white transition-colors">
            {isOpen ? <ChevronUp size={20} /> : <ChevronDown size={20} />}
          </div>
        </div>
      </div>

      {isOpen && (
        <div className="p-5 space-y-5">
          {/* ── Providers & Compliance Drawer ──────────────────────────────── */}
          {showProviders && (
            <div className="p-4 rounded-xl bg-slate-950/70 border border-slate-800 text-xs text-slate-300 space-y-3">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-200 flex items-center gap-1.5">
                  <ShieldCheck size={16} className="text-emerald-400" />
                  Provider Failover Status & Compliance Controls
                </span>
                <span className="text-[11px] text-slate-400">
                  Strictly respects robots.txt & terms of service
                </span>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
                {Object.entries(providers).map(([pName, pData]) => {
                  const statusColors = {
                    available: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30',
                    rate_limited: 'bg-amber-500/10 text-amber-400 border-amber-500/30',
                    quota_exhausted: 'bg-red-500/10 text-red-400 border-red-500/30',
                    authentication_error: 'bg-rose-500/10 text-rose-400 border-rose-500/30',
                    temporarily_unavailable: 'bg-yellow-500/10 text-yellow-400 border-yellow-500/30',
                    disabled: 'bg-slate-800 text-slate-400 border-slate-700',
                    no_results: 'bg-slate-800 text-slate-400 border-slate-700',
                  }
                  return (
                    <div
                      key={pName}
                      className="p-2.5 rounded-lg bg-slate-900 border border-slate-800/80 flex flex-col justify-between"
                    >
                      <div className="flex items-center justify-between mb-1">
                        <span className="font-medium capitalize text-slate-200">
                          {pName.replace(/_/g, ' ')}
                        </span>
                        <span
                          className={`text-[10px] px-1.5 py-0.5 rounded border uppercase font-bold ${
                            statusColors[pData.status] || 'bg-slate-800 text-slate-400'
                          }`}
                        >
                          {pData.status}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-400 flex items-center justify-between">
                        <span>Configured: {pData.configured ? 'Yes' : 'No'}</span>
                        {pData.key_masked && (
                          <span className="font-mono text-[10px] text-slate-400">{pData.key_masked}</span>
                        )}
                      </div>
                      {pData.last_error && (
                        <p className="text-[10px] text-amber-400/90 mt-1 truncate" title={pData.last_error}>
                          {pData.last_error}
                        </p>
                      )}
                    </div>
                  )
                })}
              </div>
              <div className="p-2.5 rounded-lg bg-amber-500/5 border border-amber-500/20 text-amber-300 text-[11px] flex items-start gap-2">
                <AlertCircle size={15} className="mt-0.5 shrink-0 text-amber-400" />
                <span>
                  <strong>Authorized Source Policy:</strong> Direct scraping of third-party Maps or directories without API authorization is prohibited. Discovery uses configured authorized APIs, public search fallbacks, and safe HTTP inspection of candidate websites.
                </span>
              </div>
            </div>
          )}

          {/* ── Step 1: Source Pool Uploaders (Zero-Lag Capped Previews) ──── */}
          <SourcePoolUploader
            keywords={keywords}
            locations={locations}
            keywordsMeta={keywordsMeta}
            locationsMeta={locationsMeta}
            mergeMode={mergeMode}
            setMergeMode={setMergeMode}
            mode={mode}
            setMode={setMode}
            uploadingKw={uploadingKw}
            uploadingLoc={uploadingLoc}
            onFileUpload={handleFileUpload}
            onClearKeywords={() => setKeywords([])}
            onClearLocations={() => setLocations([])}
            onRemoveKeyword={(idx) => setKeywords((prev) => prev.filter((_, i) => i !== idx))}
            onRemoveLocation={(idx) => setLocations((prev) => prev.filter((_, i) => i !== idx))}
          />

          {/* ── Step 2: Pool Coverage + Batch Generator ───────────────────── */}
          <BatchCreatorBar
            preview={preview}
            batchSize={batchSize}
            setBatchSize={setBatchSize}
            numBatches={numBatches}
            setNumBatches={setNumBatches}
            onlyUnsearched={onlyUnsearched}
            setOnlyUnsearched={setOnlyUnsearched}
            pairingOrder={pairingOrder}
            setPairingOrder={setPairingOrder}
            batchNamePrefix={batchNamePrefix}
            setBatchNamePrefix={setBatchNamePrefix}
            autoCreateOnUpload={autoCreateOnUpload}
            setAutoCreateOnUpload={setAutoCreateOnUpload}
            creatingBatches={creatingBatches}
            onCreateBatches={() => handleCreateBatches()}
          />

          {/* ── Step 3: Batches Queue & History Table ─────────────────────── */}
          <BatchesTable
            jobs={allJobs}
            selectedJobId={selectedJobId}
            onSelectJob={(jid) => setSelectedJobId((prev) => (prev === jid ? null : jid))}
            onRunJob={handleRunJob}
            onPauseJob={handlePauseJob}
            onResumeJob={handleResumeJob}
            onStopJob={handleStopJob}
            onRestartJob={handleRestartJob}
            onDeleteJob={handleDeleteJob}
            onExportCsv={downloadDiscoveryExport}
          />

          {/* ── Step 4: Selected Batch Inspector (Results, Keywords, Combos) ─ */}
          {selectedJob && (
            <BatchInspectorPanel
              jobSummary={selectedJob}
              onClose={() => setSelectedJobId(null)}
              onRunJob={handleRunJob}
              onPauseJob={handlePauseJob}
              onResumeJob={handleResumeJob}
              onStopJob={handleStopJob}
              onRestartJob={handleRestartJob}
              onExportCsv={downloadDiscoveryExport}
            />
          )}
        </div>
      )}
    </div>
  )
}
