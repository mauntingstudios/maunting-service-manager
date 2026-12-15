import { useId } from 'react'
import { X } from 'lucide-react'
import { Checkbox, Input, Spinner } from '@maunting/ui'

export interface SuchMehrfachauswahlOption {
  value: string
  label: string
  description?: string | null
}

export interface SuchMehrfachauswahlProps {
  inputId?: string
  inputLabel: string
  placeholder?: string
  searchValue: string
  onSearchChange: (value: string) => void
  options: SuchMehrfachauswahlOption[]
  selected: SuchMehrfachauswahlOption[]
  onToggle: (option: SuchMehrfachauswahlOption) => void
  onRemove: (value: string) => void
  emptyText: string
  selectedLabel?: string
  removeLabel?: (option: SuchMehrfachauswahlOption) => string
  loading?: boolean
  disabled?: boolean
  showSelectedChips?: boolean
  maxResults?: number
  inputMaxLength?: number
}

/**
 * Skalierbare Mehrfachauswahl mit Suchfeld, begrenzter Trefferliste und
 * entfernbaren Chips. Rendert nie mehr als `maxResults` Zeilen gleichzeitig.
 */
export function SuchMehrfachauswahl({
  inputId,
  inputLabel,
  placeholder,
  searchValue,
  onSearchChange,
  options,
  selected,
  onToggle,
  onRemove,
  emptyText,
  selectedLabel,
  removeLabel,
  loading = false,
  disabled = false,
  showSelectedChips = true,
  maxResults = 50,
  inputMaxLength = 120,
}: SuchMehrfachauswahlProps) {
  const generatedId = useId()
  const fieldId = inputId ?? generatedId
  const selectedValues = new Set(selected.map((item) => item.value))
  const visibleOptions = options.slice(0, Math.max(1, maxResults))

  return (
    <div className="space-y-3">
      <Input
        id={fieldId}
        label={inputLabel}
        value={searchValue}
        onChange={(e) => onSearchChange(e.target.value)}
        placeholder={placeholder}
        maxLength={inputMaxLength}
        disabled={disabled}
      />

      {showSelectedChips && selected.length > 0 && (
        <div className="space-y-1.5">
          {selectedLabel && (
            <span className="block text-xs font-medium text-on-surface-variant">
              {selectedLabel}
            </span>
          )}
          <div className="flex flex-wrap gap-1.5">
            {selected.map((item) => (
              <span
                key={item.value}
                className="inline-flex items-center gap-1.5 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary"
              >
                <span className="max-w-48 truncate">{item.label}</span>
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => onRemove(item.value)}
                  aria-label={
                    removeLabel ? removeLabel(item) : `${item.label} entfernen`
                  }
                  className="rounded-full p-0.5 transition-colors hover:bg-primary/20 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="max-h-56 overflow-y-auto rounded-xl border border-outline-variant/40 bg-surface-container-low/35">
        {loading ? (
          <div className="flex items-center justify-center gap-2 p-4 text-xs text-on-surface-variant">
            <Spinner />
          </div>
        ) : visibleOptions.length === 0 ? (
          <p className="p-4 text-center text-xs text-on-surface-variant">{emptyText}</p>
        ) : (
          <div className="divide-y divide-outline-variant/20">
            {visibleOptions.map((option) => {
              const optionId = `${fieldId}-${option.value}`
              const checked = selectedValues.has(option.value)
              return (
                <label
                  key={option.value}
                  htmlFor={optionId}
                  className="flex cursor-pointer items-center gap-2.5 px-3 py-2 text-sm text-on-surface transition-colors hover:bg-surface-container-high/60"
                >
                  <Checkbox
                    id={optionId}
                    checked={checked}
                    disabled={disabled}
                    onCheckedChange={() => onToggle(option)}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{option.label}</span>
                    {option.description && (
                      <span className="block truncate text-xs text-on-surface-variant">
                        {option.description}
                      </span>
                    )}
                  </span>
                </label>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
