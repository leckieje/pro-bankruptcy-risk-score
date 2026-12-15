// Hatch build (VITE_RUNTIME_DATA=1): the server holds the latest model_data.json and it is fetched
// when the page opens, so a monthly update needs no rebuild. GitHub Pages build: bundled copy.
export async function fetchModelData() {
  if (import.meta.env.VITE_RUNTIME_DATA === '1') {
    const r = await fetch(`${import.meta.env.BASE_URL}model_data.json`, { cache: 'no-cache' })
    if (!r.ok) throw new Error(`model_data.json: HTTP ${r.status}`)
    return r.json()
  }
  return (await import('../data/model_data.json')).default
}

export function loadModelData(modelData) {
  const { metadata, companies, ticker_index } = modelData

  const companiesByCode = {}
  const companiesByTicker = {}

  for (const [code, entry] of Object.entries(companies)) {
    companiesByCode[code] = entry
    if (entry.ticker) {
      companiesByTicker[entry.ticker] = { ...entry, company_code: code }
    }
  }

  return { metadata, companiesByCode, companiesByTicker, ticker_index }
}

export function getCompanyData(modelDataResult, companyCodeOrTicker) {
  if (!modelDataResult || !companyCodeOrTicker) return null
  return (
    modelDataResult.companiesByCode[companyCodeOrTicker] ||
    modelDataResult.companiesByTicker[companyCodeOrTicker] ||
    null
  )
}

export function getToggleProbability(companyData, toggleKey) {
  if (!companyData?.toggle_states) return null
  return companyData.toggle_states[toggleKey] ?? null
}

export function getIndicatorOrder(modelDataResult) {
  return modelDataResult?.metadata?.indicator_order_for_toggle_key || [
    'z_score', 'quick_ratio', 'ebit_ta', 'debt_ebitda', 'tl_ta', 'fss_score'
  ]
}

export function buildToggleKey(enabledIndicators, indicatorOrder) {
  return indicatorOrder.map(ind => enabledIndicators.includes(ind) ? '1' : '0').join('')
}
