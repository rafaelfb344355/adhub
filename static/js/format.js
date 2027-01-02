// Formatação pt-BR. Ausente (null) vira "—", nunca zero.
const DASH = "—";
const cache = new Map();
const nf = (opts) => {
  const key = JSON.stringify(opts);
  if (!cache.has(key)) cache.set(key, new Intl.NumberFormat("pt-BR", opts));
  return cache.get(key);
};

export const money = (v, cur = "USD", digits = 0) =>
  v == null ? DASH : nf({ style: "currency", currency: cur, maximumFractionDigits: digits, minimumFractionDigits: digits }).format(v);
export const moneyCompact = (v, cur = "USD") =>
  v == null ? DASH : nf({ style: "currency", currency: cur, notation: "compact", maximumFractionDigits: 1 }).format(v);
export const num = (v, digits = 0) => (v == null ? DASH : nf({ maximumFractionDigits: digits, minimumFractionDigits: digits }).format(v));
export const pct = (v, digits = 2) => (v == null ? DASH : nf({ maximumFractionDigits: digits, minimumFractionDigits: digits }).format(v) + "%");
/** Variação com sinal: "+11,2%" ou "-3,0%". */
export const signed = (v, digits = 1) => `${v > 0 ? "+" : ""}${pct(v, digits)}`;
export const roas = (v) => (v == null ? DASH : nf({ maximumFractionDigits: 2, minimumFractionDigits: 2 }).format(v) + "x");
// Valor de uma meta (e do alerta de meta) na unidade dela.
export const goalValue = (metric, v, cur) => (v == null ? DASH : metric === "roas_min" ? roas(v)
  : ["acos_max", "roi_min"].includes(metric) ? pct(v, 1) : money(v, cur, ["cpa_max", "cac_max"].includes(metric) ? 2 : 0));
export const date = (iso) => {
  if (!iso) return DASH;
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}/${y}`;
};
export const dateTime = (iso) => (iso ? new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }) : DASH);

/** count(1, "linha", "linhas") vira "1 linha". */
export const count = (n, one, many) => `${num(n)} ${n === 1 ? one : many}`;

/** "melhorou" ou "piorou": a variação não pode depender só da cor. Vazio quando subir não é bom nem ruim. */
export const verdict = (change, higherIsBetter) => (change == null || higherIsBetter == null || Math.abs(change) < 0.05 ? ""
  : (change > 0) === higherIsBetter ? "melhorou" : "piorou");

// Definição única dos KPIs: rótulo, formatação e se "subir" é bom.
export const KPI_DEFS = {
  ad_spend: { label: "Investimento", fmt: (v, c) => money(v, c), higherIsBetter: null },
  revenue: { label: "Receita", fmt: (v, c) => money(v, c), higherIsBetter: true },
  roas: { label: "ROAS", fmt: (v) => roas(v), higherIsBetter: true },
  cpa: { label: "CPA", fmt: (v, c) => money(v, c, 2), higherIsBetter: false },
  ctr: { label: "CTR", fmt: (v) => pct(v), higherIsBetter: true },
  cpc: { label: "CPC", fmt: (v, c) => money(v, c, 2), higherIsBetter: false },
  conversions: { label: "Conversões", fmt: (v) => num(v), higherIsBetter: true },
};
