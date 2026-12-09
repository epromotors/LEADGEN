import React from 'react'
import { Sparkles, CheckCircle2, Clock, Layers, PlusCircle } from 'lucide-react'

export default function BatchCreatorBar({
  preview,
  batchSize,
  setBatchSize,
  numBatches,
  setNumBatches,
  onlyUnsearched,
  setOnlyUnsearched,
  pairingOrder,
  setPairingOrder,
  batchNamePrefix,
  setBatchNamePrefix,
  autoCreateOnUpload,
  setAutoCreateOnUpload,
  creatingBatches,
  onCreateBatches,
}) {
  const totalPool = preview?.total_combinations ?? 0
  const alreadySearched = preview?.already_searched_count ?? 0
  const queuedCount = preview?.queued_combinations_count ?? 0
  const neverSearched = preview?.never_searched_count ?? totalPool
  const maxAllowed = preview?.max_allowed_combinations ?? 500
  const globalSearched = preview?.global_searched_total ?? 0

  const plannedTotal = Math.min(
    onlyUnsearched ? neverSearched : totalPool,
    (Number(batchSize) || 100) * (Number(numBatches) || 1)
  )

  return (
    <div className="rounded-xl bg-gradient-to-br from-slate-900 via-slate-900/95 to-blue-950/30 border border-slate-800 p-4 space-y-4">
      {/* ── Pool Coverage Telemetry Strip ─────────────────────────────────── */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800/90">
          <div className="text-[10px] uppercase tracking-wider font-bold text-slate-400">
            Total Pool Combinations
          </div>
          <div className="text-lg font-extrabold text-white mt-0.5 tabular-nums">
            {totalPool.toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-400">
            {(preview?.keyword_count ?? 0).toLocaleString()} kw × {(preview?.location_count ?? 0).toLocaleString()} loc
          </div>
        </div>

        <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800/90">
          <div className="text-[10px] uppercase tracking-wider font-bold text-emerald-400 flex items-center gap-1">
            <CheckCircle2 size={11} /> Already Searched
          </div>
          <div className="text-lg font-extrabold text-emerald-300 mt-0.5 tabular-nums">
            {alreadySearched.toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-400">
            {globalSearched.toLocaleString()} scraped all-time
          </div>
        </div>

        <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800/90">
          <div className="text-[10px] uppercase tracking-wider font-bold text-amber-400 flex items-center gap-1">
            <Clock size={11} /> Queued in Batches
          </div>
          <div className="text-lg font-extrabold text-amber-300 mt-0.5 tabular-nums">
            {queuedCount.toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-400">
            Reserved in pending/paused
          </div>
        </div>

        <div className="p-3 rounded-lg bg-blue-950/30 border border-blue-800/50">
          <div className="text-[10px] uppercase tracking-wider font-bold text-blue-300 flex items-center gap-1">
            <Sparkles size={11} /> Never Searched Left
          </div>
          <div className="text-lg font-extrabold text-blue-200 mt-0.5 tabular-nums">
            {neverSearched.toLocaleString()}
          </div>
          <div className="text-[11px] text-blue-300/80">
            Ready for fresh batches
          </div>
        </div>
      </div>

      {/* ── Batch Builder Controls ────────────────────────────────────────── */}
      <div className="pt-3 border-t border-slate-800/80 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Layers size={15} className="text-blue-400" />
            <span className="text-xs font-bold text-white uppercase tracking-wider">
              Batch Generator
            </span>
            <div className="hidden sm:flex items-center gap-1.5 ml-2">
              {[
                { label: '5 × 100', n: 5, s: 100 },
                { label: '1 × 150', n: 1, s: 150 },
                { label: '3 × 100', n: 3, s: 100 },
                { label: '1 × 250', n: 1, s: 250 },
              ].map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  onClick={() => {
                    setNumBatches(preset.n)
                    setBatchSize(preset.s)
                  }}
                  className={`text-[11px] px-2 py-0.5 rounded border transition-colors cursor-pointer ${
                    Number(numBatches) === preset.n && Number(batchSize) === preset.s
                      ? 'bg-blue-600/20 text-blue-300 border-blue-500/40'
                      : 'bg-slate-800/70 text-slate-400 border-slate-700 hover:text-white'
                  }`}
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>

          <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={autoCreateOnUpload}
              onChange={(e) => setAutoCreateOnUpload(e.target.checked)}
              className="w-3.5 h-3.5 rounded text-blue-600 bg-slate-900 border-slate-700 cursor-pointer"
            />
            Auto-create 5 batches × 100 on file upload
          </label>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">
              Combinations / Batch
            </label>
            <input
              type="number"
              min={1}
              max={maxAllowed}
              value={batchSize}
              onChange={(e) =>
                setBatchSize(Math.min(maxAllowed, Math.max(1, parseInt(e.target.value, 10) || 1)))
              }
              className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-xs text-white focus:outline-none focus:border-blue-500 font-mono"
            />
          </div>

          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">
              Number of Batches
            </label>
            <input
              type="number"
              min={1}
              max={25}
              value={numBatches}
              onChange={(e) =>
                setNumBatches(Math.min(25, Math.max(1, parseInt(e.target.value, 10) || 1)))
              }
              className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-xs text-white focus:outline-none focus:border-blue-500 font-mono"
            />
          </div>

          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">
              Pairing Order
            </label>
            <select
              value={pairingOrder}
              onChange={(e) => setPairingOrder(e.target.value)}
              className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-xs text-white focus:outline-none focus:border-blue-500"
            >
              <option value="keyword_first">Keyword-by-Keyword</option>
              <option value="location_first">City-by-City (more kw/batch)</option>
            </select>
          </div>

          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">
              Batch Label (Optional)
            </label>
            <input
              type="text"
              value={batchNamePrefix}
              onChange={(e) => setBatchNamePrefix(e.target.value)}
              placeholder="e.g. India Remodel"
              className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-xs text-white placeholder-slate-500 focus:outline-none focus:border-blue-500"
            />
          </div>

          <button
            type="button"
            onClick={onCreateBatches}
            disabled={creatingBatches || totalPool === 0 || (onlyUnsearched && neverSearched === 0)}
            className="w-full px-4 py-2 rounded-lg bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white text-xs font-semibold flex items-center justify-center gap-2 shadow-lg shadow-blue-500/20 disabled:opacity-40 disabled:cursor-not-allowed transition-all cursor-pointer"
          >
            <PlusCircle size={15} />
            {creatingBatches
              ? 'Creating…'
              : `Create ${numBatches} Batch${Number(numBatches) > 1 ? 'es' : ''} (${plannedTotal.toLocaleString()})`}
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
          <label className="flex items-center gap-2 text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={onlyUnsearched}
              onChange={(e) => setOnlyUnsearched(e.target.checked)}
              className="w-3.5 h-3.5 rounded text-emerald-500 bg-slate-900 border-slate-700 cursor-pointer"
            />
            <span>
              <strong>Never-searched only</strong> — automatically skip all{' '}
              <span className="text-emerald-400 font-semibold">{alreadySearched.toLocaleString()}</span> searched &{' '}
              <span className="text-amber-400 font-semibold">{queuedCount.toLocaleString()}</span> queued combinations
            </span>
          </label>
          <span className="text-slate-500">
            Per-batch safety limit: {maxAllowed} combinations
          </span>
        </div>
      </div>
    </div>
  )
}
