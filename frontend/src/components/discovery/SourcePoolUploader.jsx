import React, { useMemo, useRef, useState } from 'react'
import { Upload, FileText, Globe, Search, X, Plus } from 'lucide-react'

const INITIAL_CHIP_LIMIT = 40

const ChipPoolCard = React.memo(function ChipPoolCard({
  title,
  subtitle,
  icon: Icon,
  accent,
  items,
  meta,
  uploading,
  acceptPlaceholder,
  maxHelp,
  onUploadFile,
  onClearAll,
  onRemoveItem,
}) {
  const fileRef = useRef(null)
  const [filterText, setFilterText] = useState('')
  const [visibleLimit, setVisibleLimit] = useState(INITIAL_CHIP_LIMIT)

  const filteredItems = useMemo(() => {
    const q = filterText.trim().toLowerCase()
    if (!q) {
      return items.map((val, idx) => ({ val, idx }))
    }
    const out = []
    for (let i = 0; i < items.length; i++) {
      if (items[i].toLowerCase().includes(q)) {
        out.push({ val: items[i], idx: i })
      }
    }
    return out
  }, [items, filterText])

  const shownItems = filteredItems.slice(0, visibleLimit)
  const hasMore = filteredItems.length > visibleLimit

  const borderHover = accent === 'blue' ? 'hover:border-blue-500' : 'hover:border-emerald-500'
  const iconColor = accent === 'blue' ? 'text-blue-400' : 'text-emerald-400'
  const chipStyle =
    accent === 'blue'
      ? 'bg-blue-500/10 text-blue-300 border-blue-500/20'
      : 'bg-emerald-500/10 text-emerald-300 border-emerald-500/20'

  return (
    <div className="p-4 rounded-xl bg-slate-800/40 border border-slate-800 flex flex-col justify-between gap-3">
      <div>
        <div className="flex items-center justify-between mb-1.5">
          <label className="text-sm font-semibold text-slate-200 flex items-center gap-2">
            <Icon size={16} className={iconColor} />
            {title}
            <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-slate-900 text-slate-300 border border-slate-700">
              {items.length.toLocaleString()}
            </span>
          </label>
          {items.length > 0 && (
            <button
              type="button"
              onClick={onClearAll}
              className="text-xs text-rose-400 hover:text-rose-300 transition-colors cursor-pointer"
            >
              Clear ({items.length.toLocaleString()})
            </button>
          )}
        </div>
        <p className="text-xs text-slate-400 mb-3">{subtitle}</p>

        <input
          ref={fileRef}
          type="file"
          accept=".txt"
          className="hidden"
          onChange={(e) => {
            onUploadFile(e)
          }}
        />

        <div
          onClick={() => fileRef.current?.click()}
          className={`border-2 border-dashed border-slate-700 ${borderHover} rounded-xl p-3.5 text-center cursor-pointer bg-slate-900/50 hover:bg-slate-900 transition-all`}
        >
          <Upload size={18} className={`mx-auto ${iconColor} mb-1`} />
          <span className="text-xs font-medium text-slate-300 block">
            {uploading ? 'Uploading & validating…' : acceptPlaceholder}
          </span>
          <span className="text-[10px] text-slate-400">{maxHelp}</span>
        </div>

        {meta && (
          <div className="text-[11px] text-slate-400 bg-slate-900/80 p-2 rounded-lg border border-slate-800 mt-2.5 flex flex-wrap gap-x-3 gap-y-1">
            <span className="text-emerald-400 font-semibold">✓ {meta.valid_count} Valid</span>
            <span>• {meta.ignored_count} Ignored</span>
            <span>• {meta.duplicate_count} Duplicates</span>
            {meta.rejected_count > 0 && (
              <span className="text-amber-400">• {meta.rejected_count} Rejected</span>
            )}
          </div>
        )}

        {meta?.invalid_entries?.length > 0 && (
          <div className="text-[11px] bg-amber-500/10 border border-amber-500/20 p-2 rounded-lg mt-2 text-amber-300">
            <span className="font-semibold block">
              ⚠️ {meta.invalid_entries.length} excluded entries:
            </span>
            <span className="text-slate-400 truncate block">
              {meta.invalid_entries.slice(0, 3).join(', ')}
            </span>
          </div>
        )}
      </div>

      {/* Virtualized / Capped Preview — prevents DOM slowdown with 1,000+ entries */}
      {items.length > 0 && (
        <div className="pt-2 border-t border-slate-800/80 space-y-2">
          <div className="flex items-center gap-2">
            <div className="relative flex-1">
              <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                value={filterText}
                onChange={(e) => {
                  setFilterText(e.target.value)
                  setVisibleLimit(INITIAL_CHIP_LIMIT)
                }}
                placeholder={`Filter ${items.length.toLocaleString()} entries…`}
                className="w-full pl-7 pr-6 py-1 text-[11px] bg-slate-900 border border-slate-700/80 rounded-lg text-slate-200 placeholder-slate-500 focus:outline-none focus:border-blue-500"
              />
              {filterText && (
                <button
                  type="button"
                  onClick={() => setFilterText('')}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white"
                >
                  <X size={11} />
                </button>
              )}
            </div>
            <span className="text-[10px] text-slate-400 whitespace-nowrap font-mono">
              {shownItems.length}/{filteredItems.length}
            </span>
          </div>

          <div className="max-h-28 overflow-y-auto pr-1 flex flex-wrap gap-1.5">
            {shownItems.map(({ val, idx }) => (
              <span
                key={`${idx}-${val}`}
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] border ${chipStyle}`}
              >
                <span className="truncate max-w-[180px]" title={val}>{val}</span>
                <button
                  type="button"
                  onClick={() => onRemoveItem(idx)}
                  className="hover:text-rose-400 cursor-pointer"
                  title="Remove entry"
                >
                  <X size={11} />
                </button>
              </span>
            ))}
          </div>

          {hasMore && (
            <button
              type="button"
              onClick={() => setVisibleLimit((prev) => prev + 80)}
              className="text-[11px] text-blue-400 hover:text-blue-300 flex items-center gap-1 cursor-pointer"
            >
              <Plus size={11} /> Show more ({filteredItems.length - visibleLimit} remaining)
            </button>
          )}
        </div>
      )}
    </div>
  )
})

export default function SourcePoolUploader({
  keywords,
  locations,
  keywordsMeta,
  locationsMeta,
  mergeMode,
  setMergeMode,
  mode,
  setMode,
  uploadingKw,
  uploadingLoc,
  onFileUpload,
  onClearKeywords,
  onClearLocations,
  onRemoveKeyword,
  onRemoveLocation,
}) {
  return (
    <div className="space-y-4">
      <div className="p-3 rounded-xl bg-slate-800/25 border border-slate-800/80 flex flex-wrap items-center justify-between gap-3 text-xs">
        <div className="flex items-center gap-2.5">
          <input
            id="merge-mode-toggle"
            type="checkbox"
            checked={mergeMode}
            onChange={(e) => setMergeMode(e.target.checked)}
            className="w-4 h-4 rounded text-blue-600 bg-slate-900 border-slate-700 focus:ring-blue-500 cursor-pointer"
          />
          <label htmlFor="merge-mode-toggle" className="text-slate-200 font-medium cursor-pointer select-none">
            Merge uploaded entries with existing lists
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11px] text-slate-400 mr-1">Pool Source:</span>
          {[
            { id: 'uploaded_only', label: 'Uploaded Only' },
            { id: 'presets_only', label: 'Built-in Presets' },
            { id: 'combine', label: 'Combine Both' },
          ].map((opt) => (
            <button
              key={opt.id}
              type="button"
              onClick={() => setMode(opt.id)}
              className={`text-xs px-2.5 py-1 rounded-lg border transition-all cursor-pointer ${
                mode === opt.id
                  ? 'bg-blue-600 border-blue-500 text-white font-medium shadow-sm shadow-blue-600/30'
                  : 'bg-slate-900 border-slate-700 text-slate-300 hover:bg-slate-800'
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <ChipPoolCard
          title="Keywords Pool (.txt)"
          subtitle="Multi-niche (Category | kw1 | kw2) or one per line. Comments (#) ignored."
          icon={FileText}
          accent="blue"
          items={keywords}
          meta={keywordsMeta}
          uploading={uploadingKw}
          acceptPlaceholder="Click to upload keywords.txt"
          maxHelp="Max 1,000 entries · UTF-8 · 1 MB"
          onUploadFile={(e) => onFileUpload(e, 'keywords')}
          onClearAll={onClearKeywords}
          onRemoveItem={onRemoveKeyword}
        />

        <ChipPoolCard
          title="Locations Pool (.txt)"
          subtitle="Target locations (e.g. IN:Roorkee, Roorkee, Uttarakhand, Austin, Texas)."
          icon={Globe}
          accent="emerald"
          items={locations}
          meta={locationsMeta}
          uploading={uploadingLoc}
          acceptPlaceholder="Click to upload locations.txt"
          maxHelp="Max 1,000 entries · UTF-8 · 1 MB"
          onUploadFile={(e) => onFileUpload(e, 'locations')}
          onClearAll={onClearLocations}
          onRemoveItem={onRemoveLocation}
        />
      </div>
    </div>
  )
}
