import { ScannerReadingNote } from "@/components/ScannerReadingNote";
import { TimelineDatePicker } from "@/components/TimelineDatePicker";
import { TimelineStockChart, type ChartPriceLevel } from "@/components/TimelineStockChart";
import {
  AdvancedButton,
  Clip,
  PageToolbar,
  PctCell,
  ToolbarDivider,
  pctTone,
} from "@/components/dense";
import {
  MomentumScannerAdvanced,
  SCANNER_ALL_FILTER,
  type FnoGroupFilter,
} from "@/pages/scanner/MomentumScannerAdvanced";
import { MomentumScannerFilters } from "@/pages/scanner/MomentumScannerFilters";
import { CompanyNewsSidebar } from "@/components/news/CompanyNewsSidebar";
import { StockFundamentalsPanel } from "@/components/StockFundamentalsPanel";
import { AppButton } from "@/components/mui";
import {
  fetchScannerDates,
  fetchScannerResults,
  fetchScannerStatus,
  ensureScannerDerivatives,
  fetchFno,
  fetchFundamentallyStrong,
  fetchStockFundamentals,
  fetchTimelineCandles,
  fetchTimelineStats,
  runScanner,
  syncStockFundamentals,
  type ScannerBatchMode,
  type ScannerPatternId,
  type ScannerOdds,
  type ScannerPatternSignal,
  type ScannerTradePlan,
  type ScannerScanMode,
  type StockFundamentals,
  type TimelineCandlePoint,
} from "@/lib/api";
import { clampWeekday, localTodayIso, nearestWeekday } from "@/lib/dates";
import { loadUiPrefs, saveUiPrefs } from "@/lib/uiPrefs";
import RefreshIcon from "@mui/icons-material/Refresh";
import DocumentScannerIcon from "@mui/icons-material/DocumentScanner";
import Alert from "@mui/material/Alert";
import FormControl from "@mui/material/FormControl";
import InputLabel from "@mui/material/InputLabel";
import LinearProgress from "@mui/material/LinearProgress";
import MenuItem from "@mui/material/MenuItem";
import Select, { type SelectChangeEvent } from "@mui/material/Select";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import TextField from "@mui/material/TextField";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  copyTextToClipboard,
  describeScannerWhy,
  EARLY_SETUP_PATTERNS,
  fundamentalPassFromRow,
  foOverlayTone,
  formatSignalMovePct,
  pre20dReturnFromRow,
  SCANNER_PATTERN_LABELS,
  scannerToExportJson,
  signalDayMovePct,
  signalStatus,
  statusLabel,
  timingClassFromRow,
  timingClassLabel,
  type ScannerSignalStatus,
  type TimingClass,
} from "@/lib/scannerExport";
import { extractProfileMarketCap, extractProfileSector, FUNDAMENTALLY_STRONG_TOOLTIP, fundamentalStrongFromDetails } from "@/lib/fundamentalsMeta";
import { computeVcpOverlay } from "@/lib/vcpOverlay";
import { AlertTriangle, RefreshCw, Star, TrendingUp } from "lucide-react";

const PAGE_SIZE = 80;
const ALL_FILTER = SCANNER_ALL_FILTER;

const SCANNER_PREFS_KEY = "trading.scanner.prefs";
type ScannerUiPrefs = {
  tradeDate: string;
  scanMode: ScannerScanMode;
  pattern: string;
  /** Empty: every sector. */
  sectors: string[];
  fnoGroup: FnoGroupFilter;
  minScore: string;
  triggeredOnly: boolean;
  setupOnly: boolean;
  macroPassOnly: boolean;
  fundamentalPassOnly: boolean;
  fundamentallyStrongOnly: boolean;
  groupBySector: boolean;
};
const DEFAULT_SCANNER_PREFS: ScannerUiPrefs = {
  tradeDate: "",
  scanMode: "confirmation",
  pattern: ALL_FILTER,
  sectors: [],
  fnoGroup: "all",
  minScore: "70",
  triggeredOnly: false,
  setupOnly: false,
  macroPassOnly: false,
  fundamentalPassOnly: false,
  fundamentallyStrongOnly: false,
  groupBySector: false,
};

const NO_SECTOR = "Other";

function sectorOf(row: ScannerPatternSignal): string {
  return row.sector?.trim() || NO_SECTOR;
}

/** Stock counts by sector, most first, for the sector filter's menu. */
function sectorCounts(rows: ScannerPatternSignal[]): Array<{ name: string; count: number }> {
  const tickers = new Map<string, Set<string>>();
  for (const row of rows) {
    const sector = sectorOf(row);
    const seen = tickers.get(sector) ?? new Set<string>();
    seen.add(row.ticker);
    tickers.set(sector, seen);
  }
  return [...tickers.entries()]
    .map(([name, seen]) => ({ name, count: seen.size }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
}

/** One stock's alerts: the pattern listed first by the scanner leads, the rest ride along. */
type StockAlerts = {
  ticker: string;
  primary: ScannerPatternSignal;
  others: ScannerPatternSignal[];
};

function combineByTicker(rows: ScannerPatternSignal[]): StockAlerts[] {
  const byTicker = new Map<string, StockAlerts>();
  for (const row of rows) {
    const held = byTicker.get(row.ticker);
    if (held) held.others.push(row);
    else byTicker.set(row.ticker, { ticker: row.ticker, primary: row, others: [] });
  }
  return [...byTicker.values()];
}

type SectorGroup = {
  sector: string;
  rows: StockAlerts[];
  topScore: number;
  triggers: number;
};

/** Stocks by sector: the most stocks first, then the best score; stocks keep the scanner's order. */
function groupBySectorRows(stocks: StockAlerts[]): SectorGroup[] {
  const groups = new Map<string, SectorGroup>();
  for (const stock of stocks) {
    const sector = sectorOf(stock.primary);
    let group = groups.get(sector);
    if (!group) {
      group = { sector, rows: [], topScore: stock.primary.score, triggers: 0 };
      groups.set(sector, group);
    }
    group.rows.push(stock);
    group.topScore = Math.max(group.topScore, stock.primary.score);
    if ([stock.primary, ...stock.others].some((row) => signalStatus(row) === "trigger")) group.triggers += 1;
  }
  return [...groups.values()].sort(
    (a, b) =>
      b.rows.length - a.rows.length ||
      b.topScore - a.topScore ||
      a.sector.localeCompare(b.sector),
  );
}

function mergeSortedDates(existing: string[], additions: string[]): string[] {
  if (!additions.length) return existing;
  return [...new Set([...existing, ...additions.filter(Boolean)])].sort((a, b) =>
    b.localeCompare(a),
  );
}

function scanDatesFromStatus(status: Awaited<ReturnType<typeof fetchScannerStatus>>): string[] {
  const dates: string[] = [];

  if (!status.running) {
    if (status.trade_date) dates.push(status.trade_date);

    const result = status.last_result;
    if (result && typeof result === "object") {
      const tradeDate = result.trade_date;
      if (typeof tradeDate === "string") dates.push(tradeDate);
      const batchDates = result.dates_scanned;
      if (Array.isArray(batchDates)) {
        dates.push(...batchDates.filter((d): d is string => typeof d === "string"));
      }
    }
    return dates;
  }

  if (status.batch_dates?.length && status.batch_day_index && status.batch_day_index > 1) {
    dates.push(...status.batch_dates.slice(0, status.batch_day_index - 1));
  }

  return dates;
}

/** Short labels for filter dropdown only */
const PATTERN_FILTER_LABELS: Record<ScannerPatternId, string> = {
  vcp: "VCP",
  high_tight_flag: "HTF",
  pole_flag: "Pole & Flag",
  pocket_pivot: "Pocket Pivot",
  pocket_pivot_setup: "PP Setup",
  inside_bar_cluster: "Inside Bar",
  power_gap: "Power Gap",
  tight_range_near_pivot: "Tight Range",
  darvas_pre_setup: "Darvas Setup",
};

function formatScore(value: number): string {
  return value.toFixed(1);
}

function FnoStarMark({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <span title="F&O stock" aria-label="F&O stock">
      <Star className="h-3 w-3 shrink-0 fill-amber-400 text-amber-400" aria-hidden />
    </span>
  );
}

function SectorGroupRows({
  group,
  collapsed,
  onToggle,
  renderRow,
}: {
  group: SectorGroup;
  collapsed: boolean;
  onToggle: () => void;
  renderRow: (stock: StockAlerts) => ReactNode;
}) {
  return (
    <>
      <tr
        className="cursor-pointer bg-surface/60 hover:bg-surface"
        onClick={onToggle}
        aria-expanded={!collapsed}
      >
        <td colSpan={5} className="border-y border-surface-border py-1">
          <div className="flex items-center gap-2 text-data-sm">
            <span className="w-3 text-slate-400" aria-hidden>
              {collapsed ? "▸" : "▾"}
            </span>
            <span className="min-w-0 truncate font-semibold text-slate-100">{group.sector}</span>
            <span className="shrink-0 tabular-nums text-slate-400">
              {group.rows.length} {group.rows.length === 1 ? "stock" : "stocks"}
            </span>
            {group.triggers > 0 && (
              <span className="shrink-0 tabular-nums text-emerald-300">{group.triggers} trigger</span>
            )}
            <span className="ml-auto shrink-0 tabular-nums text-slate-300" title="Best score in the sector">
              Top {formatScore(group.topScore)}
            </span>
          </div>
        </td>
      </tr>
      {!collapsed && group.rows.map(renderRow)}
    </>
  );
}

const ODDS_BASIS: Record<ScannerOdds["basis"], string> = {
  pattern_status_score: "same pattern, status and score band",
  pattern_status: "same pattern and status",
  pattern: "same pattern",
};

function oddsTitle(odds: ScannerOdds): string {
  return (
    `${odds.sample.toLocaleString()} past alerts (${ODDS_BASIS[odds.basis]}): ` +
    `+${odds.target_atr}×ATR came before −${odds.stop_atr}×ATR within ${odds.horizon} sessions ` +
    `in ${odds.up_pct}%, the stop came first in ${odds.down_pct}%, neither in ${odds.none_pct}%.`
  );
}

function OddsCell({ odds }: { odds: ScannerOdds | null | undefined }) {
  if (!odds) {
    return (
      <span className="text-slate-500" title="Too few past alerts like this one to estimate">
        —
      </span>
    );
  }
  return (
    <span className="inline-flex gap-1 whitespace-nowrap tabular-nums" title={oddsTitle(odds)}>
      <span className="text-emerald-300">↑{odds.up_pct.toFixed(0)}</span>
      <span className="text-rose-300">↓{odds.down_pct.toFixed(0)}</span>
    </span>
  );
}

const PLAN_COLORS = { entry: "#38bdf8", stop: "#f87171", targets: ["#4ade80", "#16a34a"] } as const;

function formatRupees(value: number): string {
  return `₹${value.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
}

function planPriceLevels(plan: ScannerTradePlan): ChartPriceLevel[] {
  return [
    { price: plan.entry, title: "Entry", color: PLAN_COLORS.entry, dashed: true },
    { price: plan.stop, title: "Stop", color: PLAN_COLORS.stop },
    ...plan.targets.map((t, i) => ({
      price: t.price,
      title: `T${i + 1}`,
      color: PLAN_COLORS.targets[i] ?? PLAN_COLORS.targets[0],
      dashed: true,
    })),
  ];
}

function TradePlanStrip({ plan }: { plan: ScannerTradePlan }) {
  const gainPct = (price: number) => ((price - plan.entry) / plan.entry) * 100;
  return (
    <div className="flex shrink-0 flex-wrap items-baseline gap-x-4 gap-y-0.5 rounded-md border border-surface-border bg-surface/40 px-2 py-1 text-data-sm tabular-nums">
      <span title={plan.entry_basis}>
        <span className="text-slate-400">{plan.entry_type === "buy_stop" ? "Buy above " : "Entry "}</span>
        <span className="font-mono text-sky-300">{formatRupees(plan.entry)}</span>
      </span>
      <span title={`${plan.stop_basis}; ${plan.risk_atr}×ATR (ATR ${formatRupees(plan.atr)})`}>
        <span className="text-slate-400">Stop </span>
        <span className="font-mono text-rose-300">{formatRupees(plan.stop)}</span>
        <span className="text-slate-400"> −{plan.risk_pct.toFixed(1)}%</span>
      </span>
      {plan.targets.map((t, i) => (
        <span key={t.basis} title={t.basis === "measured move" ? "Pole height added to the flag high" : `${t.r}× the risk above entry`}>
          <span className="text-slate-400">T{i + 1} </span>
          <span className="font-mono text-emerald-300">{formatRupees(t.price)}</span>
          <span className="text-slate-400">
            {" "}+{gainPct(t.price).toFixed(1)}% · {t.basis === "measured move" ? `measured ${t.r}R` : t.basis}
          </span>
        </span>
      ))}
      <span className="text-data-xs text-slate-500">
        {plan.entry_basis} · stop {plan.stop_basis}
      </span>
    </div>
  );
}

function StatusBadge({ status }: { status: ScannerSignalStatus }) {
  const tone =
    status === "trigger"
      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
      : status === "setup"
        ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
        : "border-slate-500/40 bg-slate-500/10 text-slate-400";
  return (
    <span className={`inline-block whitespace-nowrap rounded border px-1.5 py-px text-[10px] font-semibold ${tone}`}>
      {statusLabel(status)}
    </span>
  );
}

function TimingBadge({ timing }: { timing: TimingClass | null }) {
  if (!timing) {
    return <span className="text-[10px] text-slate-500">—</span>;
  }
  const tone =
    timing === "early"
      ? "border-sky-500/40 bg-sky-500/15 text-sky-300"
      : timing === "extended"
        ? "border-red-500/40 bg-red-500/15 text-red-300"
        : "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
  return (
    <span className={`inline-block whitespace-nowrap rounded border px-1.5 py-px text-[10px] font-semibold ${tone}`}>
      {timingClassLabel(timing)}
    </span>
  );
}

function GatePill({
  kind,
  pass,
  stateOverride,
  titleOverride,
}: {
  kind: "macro" | "fund" | "fo";
  pass: boolean | null;
  stateOverride?: string;
  titleOverride?: string;
}) {
  const short = kind === "macro" ? "Macro" : kind === "fund" ? "Fund" : "FO";
  const state =
    stateOverride ??
    (kind === "fo" && pass === false ? "warn" : pass === true ? "pass" : pass === false ? "fail" : "n/a");
  const title =
    titleOverride ??
    (kind === "macro"
      ? pass === true
        ? "Minervini trend template met (price > SMA50 > SMA150 > SMA200, 52w position OK)"
        : pass === false
          ? "Macro trend template not met — Stage-2 uptrend criteria failed"
          : "Macro trend not evaluated"
      : kind === "fund"
        ? pass === true
          ? "Fundamentals pass — ROE ≥ 15% and ROCE ≥ 12% (when available)"
          : pass === false
            ? "Fundamentals fail — below ROE/ROCE thresholds"
            : "Fundamentals not cached or ratios missing"
        : pass === true
          ? "F&O confirms — long build-up (price ↑, option OI ↑) or supportive PCR shift"
          : pass === false
            ? "F&O caution — short covering or fragile OI structure"
            : "F&O overlay n/a — sync derivative snapshots (--all-fno) for this symbol");
  const tone =
    kind === "fo" && state === "neutral"
      ? "border-sky-500/30 bg-sky-500/10 text-sky-300"
      : kind === "fo" && pass === false
      ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
      : pass === true
        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
        : pass === false
          ? "border-red-500/30 bg-red-500/10 text-red-300"
          : "border-surface-border bg-surface/50 text-slate-400";
  return (
    <span
      className={`inline-block whitespace-nowrap rounded border px-1 text-[10px] leading-[14px] ${tone}`}
      title={title}
    >
      {short} {state}
    </span>
  );
}

function needsFoDerivativeSync(row: ScannerPatternSignal): boolean {
  const fo = row.details?.fo_overlay as Record<string, unknown> | undefined;
  if (!fo) return true;
  return fo.available !== true && fo.reason === "no_derivative_snapshot";
}

function foGateDisplay(row: ScannerPatternSignal): {
  pass: boolean | null;
  state: string;
  title: string;
} {
  const fo = row.details?.fo_overlay as Record<string, unknown> | undefined;
  if (!fo || fo.available !== true) {
    return {
      pass: null,
      state: "n/a",
      title:
        fo?.reason === "no_derivative_snapshot"
          ? "No option-chain snapshot for this date — auto-sync on load or run market-info sync"
          : "F&O overlay n/a — derivative data not loaded for this symbol/date",
    };
  }
  if (fo.would_reject === true) {
    return {
      pass: false,
      state: "warn",
      title: "F&O short build-up — would reject on fresh scan",
    };
  }
  const tone = foOverlayTone(row);
  if (tone === "confirm") {
    return {
      pass: true,
      state: "pass",
      title: "F&O confirms — long build-up (price ↑, option OI ↑) or supportive PCR shift",
    };
  }
  if (tone === "caution") {
    return {
      pass: false,
      state: "warn",
      title: "F&O caution — short covering or fragile OI structure",
    };
  }
  return {
    pass: null,
    state: "neutral",
    title: "F&O data loaded — neutral OI/price mix (no strong institutional signal)",
  };
}

export function MomentumScannerPage() {
  const initialPrefs = loadUiPrefs(SCANNER_PREFS_KEY, DEFAULT_SCANNER_PREFS);
  const [stats, setStats] = useState<Awaited<ReturnType<typeof fetchTimelineStats>> | null>(null);
  const [scanDates, setScanDates] = useState<string[]>([]);
  const [refinedScanDates, setRefinedScanDates] = useState<string[]>([]);
  const [tradeDate, setTradeDate] = useState(initialPrefs.tradeDate);
  const [scanMode, setScanMode] = useState<ScannerScanMode>(
    initialPrefs.scanMode === "early_setup" ? "early_setup" : "confirmation",
  );
  const [pattern, setPattern] = useState<ScannerPatternId | typeof ALL_FILTER>(
    (initialPrefs.pattern as ScannerPatternId | typeof ALL_FILTER) || ALL_FILTER,
  );
  const [selectedSectors, setSelectedSectors] = useState<string[]>(
    Array.isArray(initialPrefs.sectors) ? initialPrefs.sectors.filter((s) => typeof s === "string") : [],
  );
  const selectedSectorSet = useMemo(() => new Set(selectedSectors), [selectedSectors]);
  /** Every alert for the query before the sector filter: the sector menu's counts. */
  const [sectorPool, setSectorPool] = useState<ScannerPatternSignal[]>([]);
  const [fnoGroup, setFnoGroup] = useState<FnoGroupFilter>(
    initialPrefs.fnoGroup === "fno" || initialPrefs.fnoGroup === "non_fno"
      ? initialPrefs.fnoGroup
      : "all",
  );
  const [minScore, setMinScore] = useState(initialPrefs.minScore || "70");
  const [triggeredOnly, setTriggeredOnly] = useState(Boolean(initialPrefs.triggeredOnly));
  const [setupOnly, setSetupOnly] = useState(Boolean(initialPrefs.setupOnly));
  const [macroPassOnly, setMacroPassOnly] = useState(Boolean(initialPrefs.macroPassOnly));
  const [fundamentalPassOnly, setFundamentalPassOnly] = useState(
    Boolean(initialPrefs.fundamentalPassOnly),
  );
  const [fundamentallyStrongOnly, setFundamentallyStrongOnly] = useState(
    Boolean(initialPrefs.fundamentallyStrongOnly),
  );
  const [groupBySector, setGroupBySector] = useState(Boolean(initialPrefs.groupBySector));
  const [collapsedSectors, setCollapsedSectors] = useState<Set<string>>(() => new Set());
  const [strongSymbols, setStrongSymbols] = useState<string[]>([]);
  const strongSymbolSet = useMemo(() => new Set(strongSymbols), [strongSymbols]);
  const [page, setPage] = useState(0);

  const [rows, setRows] = useState<ScannerPatternSignal[]>([]);
  const [exportRows, setExportRows] = useState<ScannerPatternSignal[]>([]);
  const [total, setTotal] = useState(0);
  const [scanAlertsCount, setScanAlertsCount] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [bootLoading, setBootLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [copyingJson, setCopyingJson] = useState(false);
  const [copyMessage, setCopyMessage] = useState<string | null>(null);
  const [exportJsonOpen, setExportJsonOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const [selectedRow, setSelectedRow] = useState<ScannerPatternSignal | null>(null);
  const [chartHistory, setChartHistory] = useState<TimelineCandlePoint[]>([]);
  const [chartSource, setChartSource] = useState("local");
  const [chartLoading, setChartLoading] = useState(false);
  const [chartError, setChartError] = useState<string | null>(null);
  const [foSyncing, setFoSyncing] = useState(false);
  const [foSyncNote, setFoSyncNote] = useState<string | null>(null);

  const [fundamentals, setFundamentals] = useState<StockFundamentals | null>(null);
  const [fundamentalsLoading, setFundamentalsLoading] = useState(false);
  const [fundamentalsError, setFundamentalsError] = useState<string | null>(null);
  const [fundamentalsSyncing, setFundamentalsSyncing] = useState(false);
  const [showFundamentals, setShowFundamentals] = useState(() => {
    try {
      return localStorage.getItem("trading.showFundamentals") !== "false";
    } catch {
      return true;
    }
  });
  const [showCompanyNews, setShowCompanyNews] = useState(() => {
    try {
      return localStorage.getItem("trading.showCompanyNews") !== "false";
    } catch {
      return true;
    }
  });
  const [fnoSymbols, setFnoSymbols] = useState<string[]>([]);
  const fnoSymbolSet = useMemo(() => new Set(fnoSymbols), [fnoSymbols]);

  const toggleFundamentals = useCallback(() => {
    setShowFundamentals((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("trading.showFundamentals", String(next));
      } catch {
        /* ignore */
      }
      return next;
    });
  }, []);

  const toggleCompanyNews = useCallback(() => {
    setShowCompanyNews((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("trading.showCompanyNews", String(next));
      } catch {
        /* ignore */
      }
      return next;
    });
  }, []);

  const [showVcpOverlay, setShowVcpOverlay] = useState(() => {
    try {
      return localStorage.getItem("trading.scannerVcpOverlay") !== "false";
    } catch {
      return true;
    }
  });

  const toggleVcpOverlay = useCallback(() => {
    setShowVcpOverlay((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("trading.scannerVcpOverlay", String(next));
      } catch {
        /* ignore */
      }
      return next;
    });
  }, []);

  const [scanRunning, setScanRunning] = useState(false);
  const [scanStatus, setScanStatus] = useState<Awaited<ReturnType<typeof fetchScannerStatus>> | null>(null);
  const scanPollRef = useRef<number | null>(null);
  const loadRequestRef = useRef(0);

  const today = nearestWeekday(localTodayIso());
  const minScoreNum = parseFloat(minScore);
  const filterInvalid = Number.isNaN(minScoreNum) || minScoreNum < 0;
  const earlySetupMode = scanMode === "early_setup";
  const filtersActive =
    earlySetupMode ||
    pattern !== ALL_FILTER ||
    selectedSectors.length > 0 ||
    fnoGroup !== "all" ||
    minScoreNum > 0 ||
    triggeredOnly ||
    setupOnly ||
    macroPassOnly ||
    fundamentalPassOnly ||
    fundamentallyStrongOnly;

  const resultsQuery = useMemo(() => {
    const shared = {
      tradeDate,
      macroPassOnly,
      fundamentalPassOnly,
    };
    if (earlySetupMode) {
      return {
        ...shared,
        minScore: 75,
        setupOnly: true,
        triggeredOnly: false,
        patterns: EARLY_SETUP_PATTERNS,
        maxPre20dReturn: 20,
        maxSignalDayReturn: 2,
        sort: "setup_first" as const,
      };
    }
    return {
      ...shared,
      minScore: minScoreNum,
      setupOnly,
      triggeredOnly,
      pattern: pattern === ALL_FILTER ? undefined : pattern,
      sort: "score" as const,
    };
  }, [
    tradeDate,
    macroPassOnly,
    fundamentalPassOnly,
    earlySetupMode,
    minScoreNum,
    setupOnly,
    triggeredOnly,
    pattern,
  ]);

  const loadMeta = useCallback(async () => {
    const [statsRes, datesRes] = await Promise.all([
      fetchTimelineStats(),
      fetchScannerDates(),
    ]);
    setStats(statsRes);
    setScanDates(datesRes.dates);
    setRefinedScanDates(datesRes.refined_dates ?? []);
    setTradeDate((current) => {
      if (current) return current;
      const pick = (iso: string) => clampWeekday(iso, statsRes.min_trade_date, today);
      const defaultDate =
        datesRes.latest_with_alerts ||
        datesRes.dates[0] ||
        statsRes.max_trade_date ||
        today;
      return pick(defaultDate);
    });
  }, [today]);

  const loadFundamentals = useCallback(async (ticker: string) => {
    setFundamentalsLoading(true);
    setFundamentalsError(null);
    try {
      const payload = await fetchStockFundamentals(ticker, true);
      setFundamentals(payload);
    } catch (err) {
      setFundamentals(null);
      setFundamentalsError(
        err instanceof Error ? err.message : `No fundamentals for ${ticker}`,
      );
    } finally {
      setFundamentalsLoading(false);
    }
  }, []);

  const ensureFoDerivatives = useCallback(
    async (tickers: string[], asOfDate: string): Promise<boolean> => {
      const unique = [...new Set(tickers.map((t) => t.toUpperCase()))].filter((t) =>
        fnoSymbolSet.has(t),
      );
      if (!unique.length) return false;
      setFoSyncing(true);
      setFoSyncNote(null);
      try {
        const result = await ensureScannerDerivatives({
          tradeDate: asOfDate,
          tickers: unique,
        });
        if (result.synced.length > 0) {
          setFoSyncNote(`Fetched F&O data for ${result.synced.join(", ")}`);
          return true;
        }
        if (result.failed.length > 0) {
          setFoSyncNote(`F&O sync failed for ${result.failed.map((f) => f.symbol).join(", ")}`);
        }
        return false;
      } catch (err) {
        setFoSyncNote(
          err instanceof Error ? err.message : "Could not fetch F&O derivative data",
        );
        return false;
      } finally {
        setFoSyncing(false);
      }
    },
    [fnoSymbolSet],
  );

  const loadChart = useCallback(async (row: ScannerPatternSignal) => {
    let activeRow = row;
    if (fnoSymbolSet.has(row.ticker) && needsFoDerivativeSync(row)) {
      const synced = await ensureFoDerivatives([row.ticker], row.trade_date);
      if (synced) {
        try {
          const refreshed = await fetchScannerResults({
            ...resultsQuery,
            limit: PAGE_SIZE,
            offset: page * PAGE_SIZE,
          });
          setRows(refreshed.results);
          activeRow =
            refreshed.results.find(
              (r) => r.ticker === row.ticker && r.pattern_type === row.pattern_type,
            ) ?? row;
        } catch {
          /* keep original row */
        }
      }
    }
    setSelectedRow(activeRow);
    setChartLoading(true);
    setChartError(null);
    setFundamentals(null);
    setFundamentalsError(null);
    try {
      const payload = await fetchTimelineCandles(activeRow.ticker);
      setChartHistory(payload.history);
      setChartSource(payload.source);
    } catch (err) {
      setChartHistory([]);
      setChartError(err instanceof Error ? err.message : `No chart data for ${activeRow.ticker}`);
    } finally {
      setChartLoading(false);
    }
    void loadFundamentals(activeRow.ticker);
  }, [
    loadFundamentals,
    fnoSymbolSet,
    ensureFoDerivatives,
    resultsQuery,
    page,
  ]);

  const clientFilterActive =
    fnoGroup !== "all" || fundamentallyStrongOnly || selectedSectors.length > 0;

  /** Listing and fundamentals filters: everything client-side except the sectors. */
  const applyListingFilters = useCallback(
    (items: ScannerPatternSignal[]) => {
      let next = items;
      if (fnoGroup !== "all") {
        next = next.filter((row) => {
          const isFno = fnoSymbolSet.has(row.ticker.toUpperCase());
          return fnoGroup === "fno" ? isFno : !isFno;
        });
      }
      if (fundamentallyStrongOnly) {
        next = next.filter((row) => {
          const fromDetails = fundamentalStrongFromDetails(row.details);
          if (fromDetails != null) return fromDetails;
          return strongSymbolSet.has(row.ticker.toUpperCase());
        });
      }
      return next;
    },
    [fnoGroup, fnoSymbolSet, fundamentallyStrongOnly, strongSymbolSet],
  );

  const applyClientFilters = useCallback(
    (items: ScannerPatternSignal[]) => {
      const next = applyListingFilters(items);
      return selectedSectorSet.size ? next.filter((row) => selectedSectorSet.has(sectorOf(row))) : next;
    },
    [applyListingFilters, selectedSectorSet],
  );

  const sectorOptions = useMemo(() => {
    const options = sectorCounts(applyListingFilters(sectorPool));
    // A chosen sector with no alerts on this date stays listed so it can be cleared.
    for (const name of selectedSectors) {
      if (!options.some((option) => option.name === name)) options.push({ name, count: 0 });
    }
    return options;
  }, [applyListingFilters, sectorPool, selectedSectors]);

  const fetchResultsPage = useCallback(async (pageOverride?: number) => {
    const activePage = pageOverride ?? page;
    const needsClientFilter = clientFilterActive;
    if (!needsClientFilter) {
      return fetchScannerResults({
        ...resultsQuery,
        limit: PAGE_SIZE,
        offset: activePage * PAGE_SIZE,
      });
    }
    // F&O / strong membership and the sectors are filtered client-side — fetch a wide window then filter/paginate.
    const full = await fetchScannerResults({
      ...resultsQuery,
      limit: 2000,
      offset: 0,
    });
    const filtered = applyClientFilters(full.results);
    const offset = activePage * PAGE_SIZE;
    return {
      ...full,
      total: filtered.length,
      results: filtered.slice(offset, offset + PAGE_SIZE),
    };
  }, [resultsQuery, page, clientFilterActive, applyClientFilters]);

  const handleSyncFundamentals = useCallback(async () => {
    if (!selectedRow) return;
    setFundamentalsSyncing(true);
    setFundamentalsError(null);
    try {
      await syncStockFundamentals([selectedRow.ticker], true);
      await loadFundamentals(selectedRow.ticker);
    } catch (err) {
      setFundamentalsError(err instanceof Error ? err.message : "Fundamentals sync failed");
    } finally {
      setFundamentalsSyncing(false);
    }
  }, [selectedRow, loadFundamentals]);

  const loadResults = useCallback(async (pageOverride?: number) => {
    if (!tradeDate || filterInvalid) return;
    const requestId = ++loadRequestRef.current;
    const activePage = pageOverride ?? page;
    setLoading(true);
    setError(null);
    setCopyMessage(null);
    try {
      let result = await fetchResultsPage(pageOverride);
      if (requestId !== loadRequestRef.current) return;

      setHasLoaded(true);
      setRows(result.results);
      setTotal(result.total);
      setScanAlertsCount(result.scan_alerts_count ?? null);

      const fnoNeedingSync = result.results
        .filter((r) => fnoSymbolSet.has(r.ticker) && needsFoDerivativeSync(r))
        .map((r) => r.ticker);
      if (fnoNeedingSync.length > 0) {
        const synced = await ensureFoDerivatives(fnoNeedingSync, tradeDate);
        if (requestId !== loadRequestRef.current) return;
        if (synced) {
          result = await fetchResultsPage(pageOverride);
          if (requestId !== loadRequestRef.current) return;
          setRows(result.results);
          setTotal(result.total);
          setScanAlertsCount(result.scan_alerts_count ?? null);
        }
      }

      if (clientFilterActive) {
        const full = await fetchScannerResults({
          ...resultsQuery,
          limit: 2000,
          offset: 0,
        });
        if (requestId !== loadRequestRef.current) return;
        setExportRows(applyClientFilters(full.results));
      } else {
        const exportLimit = Math.min(result.total, 2000);
        if (exportLimit <= PAGE_SIZE && activePage === 0) {
          setExportRows(result.results);
        } else {
          const full = await fetchScannerResults({
            ...resultsQuery,
            limit: exportLimit,
            offset: 0,
          });
          if (requestId !== loadRequestRef.current) return;
          setExportRows(full.results);
        }
      }
      if (result.results.length > 0) {
        const first = result.results[0];
        const refreshedFirst =
          result.results.find(
            (r) => r.ticker === first.ticker && r.pattern_type === first.pattern_type,
          ) ?? first;
        void loadChart(refreshedFirst);
      } else {
        setSelectedRow(null);
        setChartHistory([]);
        setFundamentals(null);
        setFundamentalsError(null);
      }
    } catch (err) {
      if (requestId !== loadRequestRef.current) return;
      setRows([]);
      setExportRows([]);
      setTotal(0);
      setScanAlertsCount(null);
      setError(err instanceof Error ? err.message : "Failed to load scanner results");
    } finally {
      if (requestId === loadRequestRef.current) {
        setLoading(false);
      }
    }
  }, [
    tradeDate,
    pattern,
    minScoreNum,
    selectedSectors,
    triggeredOnly,
    setupOnly,
    macroPassOnly,
    fundamentalPassOnly,
    fundamentallyStrongOnly,
    page,
    filterInvalid,
    loadChart,
    fetchResultsPage,
    fnoSymbolSet,
    fnoGroup,
    applyClientFilters,
    ensureFoDerivatives,
    resultsQuery,
  ]);

  const stopScanPoll = useCallback(() => {
    if (scanPollRef.current != null) {
      window.clearInterval(scanPollRef.current);
      scanPollRef.current = null;
    }
  }, []);

  const pollScanStatus = useCallback(async () => {
    const status = await fetchScannerStatus();
    setScanStatus(status);
    const statusScanDates = scanDatesFromStatus(status);
    if (statusScanDates.length) {
      setScanDates((prev) => mergeSortedDates(prev, statusScanDates));
    }
    if (!status.running) {
      stopScanPoll();
      setScanRunning(false);
      await loadMeta();
      const batchFinished =
        status.last_result &&
        typeof status.last_result === "object" &&
        "batch" in status.last_result &&
        status.last_result.batch != null;
      if (status.trade_date && !batchFinished) {
        setTradeDate(status.trade_date);
      }
      setPage(0);
      void loadResults();
    }
  }, [stopScanPoll, loadMeta, loadResults]);

  const startScanPoll = useCallback(() => {
    stopScanPoll();
    void pollScanStatus();
    scanPollRef.current = window.setInterval(() => {
      void pollScanStatus();
    }, 1500);
  }, [stopScanPoll, pollScanStatus]);

  useEffect(() => {
    loadMeta()
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load metadata"))
      .finally(() => setBootLoading(false));
  }, [loadMeta]);

  useEffect(() => {
    saveUiPrefs(SCANNER_PREFS_KEY, {
      tradeDate,
      scanMode,
      pattern,
      sectors: selectedSectors,
      fnoGroup,
      minScore,
      triggeredOnly,
      setupOnly,
      macroPassOnly,
      fundamentalPassOnly,
      fundamentallyStrongOnly,
      groupBySector,
    } satisfies ScannerUiPrefs);
  }, [
    tradeDate,
    scanMode,
    pattern,
    selectedSectors,
    fnoGroup,
    minScore,
    triggeredOnly,
    setupOnly,
    macroPassOnly,
    fundamentalPassOnly,
    fundamentallyStrongOnly,
    groupBySector,
  ]);

  useEffect(() => {
    fetchFno()
      .then((res) => setFnoSymbols(res.symbols))
      .catch(() => setFnoSymbols([]));
    fetchFundamentallyStrong()
      .then((res) => setStrongSymbols(res.symbols))
      .catch(() => setStrongSymbols([]));
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchScannerStatus()
      .then((status) => {
        if (cancelled) return;
        setScanStatus(status);
        if (status.running) {
          setScanRunning(true);
          startScanPoll();
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      stopScanPoll();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    setPage(0);
  }, [
    tradeDate,
    pattern,
    selectedSectors,
    fnoGroup,
    minScore,
    triggeredOnly,
    setupOnly,
    macroPassOnly,
    fundamentalPassOnly,
    fundamentallyStrongOnly,
    scanMode,
  ]);

  useEffect(() => {
    if (bootLoading || !tradeDate || filterInvalid) return;
    void loadResults();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    bootLoading,
    tradeDate,
    page,
    scanMode,
    resultsQuery,
    fnoGroup,
    fundamentallyStrongOnly,
    selectedSectors,
    fnoSymbols.length,
    strongSymbols.length,
  ]);

  // The sector menu counts every alert the other filters leave, whichever sectors are picked.
  useEffect(() => {
    if (bootLoading || !tradeDate || filterInvalid) return;
    let cancelled = false;
    fetchScannerResults({ ...resultsQuery, limit: 2000, offset: 0 })
      .then((full) => {
        if (!cancelled) setSectorPool(full.results);
      })
      .catch(() => {
        if (!cancelled) setSectorPool([]);
      });
    return () => {
      cancelled = true;
    };
  }, [bootLoading, tradeDate, filterInvalid, resultsQuery]);

  // One row per stock across every match (the export set), paged here rather than by the server.
  const stocks = useMemo(() => combineByTicker(exportRows.length ? exportRows : rows), [exportRows, rows]);
  const totalPages = useMemo(() => Math.max(1, Math.ceil(stocks.length / PAGE_SIZE)), [stocks.length]);
  const pageStocks = useMemo(
    () => stocks.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE),
    [stocks, page],
  );
  const sectorGroups = useMemo(
    () => (groupBySector ? groupBySectorRows(stocks) : []),
    [groupBySector, stocks],
  );
  const toggleSectorCollapsed = useCallback((name: string) => {
    setCollapsedSectors((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }, []);
  const allSectorsCollapsed =
    sectorGroups.length > 0 && sectorGroups.every((group) => collapsedSectors.has(group.sector));
  const exportJson = useMemo(
    () => (exportRows.length ? scannerToExportJson(exportRows) : "[]"),
    [exportRows],
  );
  const scanProgressPct = useMemo(() => {
    if (!scanStatus?.total) return 0;
    return Math.min(100, Math.round((scanStatus.processed / scanStatus.total) * 100));
  }, [scanStatus]);

  const batchProgressPct = useMemo(() => {
    if (!scanStatus?.batch_day_total) return scanProgressPct;
    const dayIndex = Math.max(0, (scanStatus.batch_day_index ?? 1) - 1);
    const dayFraction = scanStatus.total > 0 ? scanStatus.processed / scanStatus.total : 0;
    return Math.min(
      100,
      Math.round(((dayIndex + dayFraction) / scanStatus.batch_day_total) * 100),
    );
  }, [scanStatus, scanProgressPct]);

  const activeProgressPct = scanStatus?.batch_day_total ? batchProgressPct : scanProgressPct;

  const startScan = useCallback(
    async (batch: ScannerBatchMode) => {
      if (!tradeDate) return;
      setScanRunning(true);
      setError(null);
      try {
        await runScanner({
          tradeDate,
          backgroundRun: true,
          batch,
        });
        startScanPoll();
      } catch (err) {
        setScanRunning(false);
        setError(err instanceof Error ? err.message : "Scanner failed to start");
      }
    },
    [tradeDate, startScanPoll],
  );

  const handleRunScan = () => void startScan("single");
  const handleRunScanMonth = () => void startScan("month");
  const handleRunScanLast7 = () => void startScan("last_7");

  const handleCopyJson = async () => {
    if (!exportRows.length) return;
    setCopyingJson(true);
    setCopyMessage(null);
    try {
      await copyTextToClipboard(exportJson);
      setCopyMessage(`Copied ${exportRows.length} rows to clipboard`);
      setExportJsonOpen(true);
    } catch (err) {
      setCopyMessage(err instanceof Error ? err.message : "Copy failed");
    } finally {
      setCopyingJson(false);
    }
  };

  const handleSearch = () => {
    if (page !== 0) {
      setPage(0);
      return;
    }
    void loadResults(0);
  };

  const noScanForDate =
    hasLoaded && !loading && total === 0 && scanAlertsCount == null && !scanDates.includes(tradeDate);
  const scanHadNoAlerts =
    hasLoaded && !loading && total === 0 && scanAlertsCount === 0 && scanDates.includes(tradeDate);
  const filteredOutAllAlerts =
    hasLoaded &&
    !loading &&
    total === 0 &&
    scanAlertsCount != null &&
    scanAlertsCount > 0 &&
    filtersActive;

  const chartSector = useMemo(() => {
    if (fundamentals?.profile) {
      return extractProfileSector(fundamentals.profile) ?? selectedRow?.sector ?? null;
    }
    return selectedRow?.sector ?? null;
  }, [fundamentals, selectedRow?.sector]);

  const chartMarketCap = useMemo(
    () => (fundamentals?.profile ? extractProfileMarketCap(fundamentals.profile) : null),
    [fundamentals],
  );

  const selectedPlanLevels = useMemo(
    () => (selectedRow?.plan ? planPriceLevels(selectedRow.plan) : undefined),
    [selectedRow],
  );
  const selectedWhy = useMemo(
    () => (selectedRow ? describeScannerWhy(selectedRow) : null),
    [selectedRow],
  );

  const selectedMovePct = useMemo(
    () => (selectedRow ? signalDayMovePct(selectedRow) : null),
    [selectedRow],
  );

  const vcpOverlay = useMemo(() => {
    if (!showVcpOverlay || !selectedRow || selectedRow.pattern_type !== "vcp") return null;
    const asOf = selectedRow.trade_date;
    if (!asOf || !chartHistory.length) return null;
    return computeVcpOverlay(chartHistory, asOf, selectedRow.details);
  }, [showVcpOverlay, selectedRow, chartHistory]);

  const activeFilterCount = [
    selectedSectors.length > 0,
    fnoGroup !== "all",
    !earlySetupMode && triggeredOnly,
    !earlySetupMode && setupOnly,
    macroPassOnly,
    fundamentallyStrongOnly,
    fundamentalPassOnly,
  ].filter(Boolean).length;

  const resetFilters = () => {
    setSelectedSectors([]);
    setFnoGroup("all");
    setTriggeredOnly(false);
    setSetupOnly(false);
    setMacroPassOnly(false);
    setFundamentallyStrongOnly(false);
    setFundamentalPassOnly(false);
  };

  const renderRow = ({ ticker, primary: row, others }: StockAlerts) => {
    const isSelected = selectedRow?.ticker === ticker;
    const status = signalStatus(row);
    const timing = timingClassFromRow(row);
    const pre20d = pre20dReturnFromRow(row);
    const fundPass = fundamentalPassFromRow(row);
    const movePct = signalDayMovePct(row);
    const isFno = fnoSymbolSet.has(row.ticker);
    return (
      <tr
        key={ticker}
        onClick={() => loadChart(row)}
        className={`dt-row ${isSelected ? "dt-selected" : ""}`}
      >
        <td className="max-w-[14rem]">
          <div className="flex items-center gap-1">
            <span className="ticker">{row.ticker}</span>
            <FnoStarMark show={isFno} />
            {(fundamentalStrongFromDetails(row.details) === true ||
              strongSymbolSet.has(row.ticker.toUpperCase())) && (
              <span
                className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1 text-[10px] font-semibold leading-[14px] text-emerald-200"
                title={FUNDAMENTALLY_STRONG_TOOLTIP}
              >
                Strong
              </span>
            )}
          </div>
          <div className="mt-0.5 flex min-w-0 items-center gap-1">
            {row.sector && !groupBySector && (
              <Clip className="min-w-0 flex-1 text-data-xs text-slate-400">{row.sector}</Clip>
            )}
            <span className="flex shrink-0 gap-0.5">
              <GatePill kind="macro" pass={row.macro_pass} />
              <GatePill kind="fund" pass={fundPass} />
              {isFno && (() => {
                const fo = foGateDisplay(row);
                return (
                  <GatePill
                    kind="fo"
                    pass={fo.pass}
                    stateOverride={fo.state}
                    titleOverride={fo.title}
                  />
                );
              })()}
            </span>
          </div>
        </td>
        <td className="max-w-[10rem] text-slate-200">
          <Clip>{SCANNER_PATTERN_LABELS[row.pattern_type]}</Clip>
          <div className="mt-0.5 flex flex-nowrap gap-0.5">
            <StatusBadge status={status} />
            <TimingBadge timing={timing} />
          </div>
          {others.length > 0 && (
            <div className="mt-0.5 flex flex-wrap gap-0.5">
              {others.map((other) => {
                const shown = isSelected && selectedRow?.pattern_type === other.pattern_type;
                return (
                  <button
                    type="button"
                    key={other.pattern_type}
                    onClick={(event) => {
                      event.stopPropagation();
                      void loadChart(other);
                    }}
                    title={`Also ${SCANNER_PATTERN_LABELS[other.pattern_type]} · ${statusLabel(signalStatus(other))} · score ${formatScore(other.score)}${
                      other.odds ? ` · ↑ ${other.odds.up_pct.toFixed(0)}% ↓ ${other.odds.down_pct.toFixed(0)}%` : ""
                    }`}
                    className={`whitespace-nowrap rounded border px-1 text-[10px] leading-[14px] ${
                      shown
                        ? "border-accent/50 bg-accent/15 text-sky-200"
                        : "border-surface-border text-slate-300 hover:text-slate-100"
                    }`}
                  >
                    + {PATTERN_FILTER_LABELS[other.pattern_type]} {formatScore(other.score)}
                  </button>
                );
              })}
            </div>
          )}
        </td>
        <td className="text-right">
          <PctCell value={pre20d} />
        </td>
        <td className="text-right">
          <PctCell value={movePct} />
        </td>
        <td className="num text-right text-data-md text-slate-100">
          {formatScore(row.score)}
          <div className="mt-0.5 text-[10px] leading-[14px]">
            <OddsCell odds={row.odds} />
          </div>
        </td>
      </tr>
    );
  };

  return (
    <div className="page-shell flex flex-col lg:flex-row">
    <main className="flex min-h-0 min-w-0 flex-1 flex-col gap-1 overflow-hidden px-1.5 py-1 sm:px-2">
      {error && (
        <Alert severity="error" className="shrink-0 py-0 text-data-sm">
          {error}
        </Alert>
      )}

      <PageToolbar
        right={<AdvancedButton onClick={() => setAdvancedOpen(true)} label="Scan options" />}
        below={
          <div className="space-y-1">
            <MomentumScannerFilters
              earlySetupMode={earlySetupMode}
              sectors={sectorOptions}
              selectedSectors={selectedSectors}
              setSelectedSectors={setSelectedSectors}
              fnoGroup={fnoGroup}
              setFnoGroup={setFnoGroup}
              triggeredOnly={triggeredOnly}
              setTriggeredOnly={setTriggeredOnly}
              setupOnly={setupOnly}
              setSetupOnly={setSetupOnly}
              macroPassOnly={macroPassOnly}
              setMacroPassOnly={setMacroPassOnly}
              fundamentallyStrongOnly={fundamentallyStrongOnly}
              setFundamentallyStrongOnly={setFundamentallyStrongOnly}
              fundamentalPassOnly={fundamentalPassOnly}
              setFundamentalPassOnly={setFundamentalPassOnly}
              activeCount={activeFilterCount}
              onReset={resetFilters}
            />
            {scanRunning && scanStatus && (
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-data-xs text-slate-300">
                    <span>
                      {scanStatus.batch_mode === "month"
                        ? "Batch · month"
                        : scanStatus.batch_mode === "last_7"
                          ? "Batch · −7d"
                          : "Scanning"}
                      {scanStatus.batch_day_total ? (
                        <>
                          {" · "}
                          <span className="font-semibold text-slate-100">
                            {scanStatus.batch_day_index}/{scanStatus.batch_day_total}
                          </span>
                        </>
                      ) : null}
                      {scanStatus.trade_date ? (
                        <>
                          {" · "}
                          <span className="font-semibold text-slate-100">{scanStatus.trade_date}</span>
                        </>
                      ) : null}
                      {scanStatus.current_ticker ? (
                        <>
                          {" · "}
                          <span className="font-semibold text-slate-100">{scanStatus.current_ticker}</span>
                        </>
                      ) : null}
                    </span>
                    <span className="tabular-nums">
                      {scanStatus.processed.toLocaleString()}/{scanStatus.total.toLocaleString()}
                      {scanStatus.total > 0 ? ` (${activeProgressPct}%)` : ""}
                      {" · "}
                      {scanStatus.alerts_count.toLocaleString()} alerts
                    </span>
                  </div>
                  <LinearProgress
                    variant="determinate"
                    value={activeProgressPct}
                    className="h-1 rounded-full"
                    sx={{ bgcolor: "background.default", borderRadius: 999 }}
                  />
                </div>
              )}
          </div>
        }
      >
        <TimelineDatePicker
          compact
          showLegend={false}
          value={tradeDate}
          onChange={setTradeDate}
          availableDates={scanDates.length ? scanDates : stats ? [stats.max_trade_date].filter(Boolean) as string[] : []}
          markedDates={scanDates}
          markedLabel="Scan done"
          accentMarkedDates={refinedScanDates}
          accentMarkedLabel="Rescanned · Darvas included"
          minDate={stats?.min_trade_date}
          maxDate={today}
          disabled={bootLoading}
        />
        <AppButton
          variant="contained"
          size="small"
          className="shrink-0"
          startIcon={
            <DocumentScannerIcon
              fontSize="small"
              className={scanRunning ? "animate-pulse" : undefined}
            />
          }
          onClick={handleRunScan}
          disabled={scanRunning || bootLoading || !tradeDate}
        >
          {scanRunning && !scanStatus?.batch_mode ? "Scanning…" : "Run scan"}
        </AppButton>

        <ToolbarDivider />

        <ToggleButtonGroup
          exclusive
          value={scanMode}
          onChange={(_e, value: ScannerScanMode | null) => {
            if (value) setScanMode(value);
          }}
          sx={{ flexShrink: 0 }}
        >
          <ToggleButton value="confirmation">Confirmation</ToggleButton>
          <ToggleButton value="early_setup">Early setup</ToggleButton>
        </ToggleButtonGroup>

        <FormControl sx={{ minWidth: 112, flexShrink: 0 }} disabled={earlySetupMode}>
          <InputLabel id="scanner-pattern-label">Pattern</InputLabel>
          <Select
            labelId="scanner-pattern-label"
            label="Pattern"
            value={pattern}
            onChange={(e: SelectChangeEvent) =>
              setPattern(e.target.value as ScannerPatternId | typeof ALL_FILTER)
            }
          >
            <MenuItem value={ALL_FILTER}>All</MenuItem>
            {Object.entries(PATTERN_FILTER_LABELS).map(([id, label]) => (
              <MenuItem key={id} value={id}>
                {label}
              </MenuItem>
            ))}
          </Select>
        </FormControl>

        <TextField
          type="number"
          label="Min score"
          value={earlySetupMode ? "75" : minScore}
          onChange={(e) => setMinScore(e.target.value)}
          disabled={earlySetupMode}
          slotProps={{ htmlInput: { min: 0, max: 100, step: 5 } }}
          sx={{ width: 84, flexShrink: 0 }}
        />

        <AppButton
          variant="outlined"
          size="small"
          className="shrink-0"
          startIcon={
            <RefreshIcon fontSize="small" className={loading ? "animate-spin" : undefined} />
          }
          onClick={handleSearch}
          disabled={loading || !tradeDate || filterInvalid}
        >
          Load
        </AppButton>

        {earlySetupMode && (
          <span className="shrink-0 whitespace-nowrap text-data-xs text-sky-300">
            Early: setup · ≤20% 20d · ≤2% day
          </span>
        )}
      </PageToolbar>

      <ScannerReadingNote tradeDate={tradeDate} />

      {/* Below 2xl the fundamentals panel sits under the chart so the table keeps all its columns. */}
      <div
        className={`grid min-h-0 flex-1 grid-cols-1 gap-1 ${
          showFundamentals
            ? "lg:grid-cols-[minmax(34rem,1fr)_minmax(0,1.25fr)] lg:grid-rows-[minmax(0,1.5fr)_minmax(0,1fr)] 2xl:grid-cols-[minmax(36rem,2fr)_minmax(0,3fr)_minmax(19rem,1fr)] 2xl:grid-rows-1"
            : "lg:grid-cols-[minmax(34rem,1fr)_minmax(0,1.35fr)] 2xl:grid-cols-[minmax(36rem,2fr)_minmax(0,3fr)]"
        }`}
      >
        <section
          className={`panel mobile-pane flex min-h-0 min-w-0 flex-col ${
            showFundamentals ? "lg:row-span-2 2xl:row-span-1" : ""
          }`}
        >
          <div className="flex shrink-0 items-center justify-between gap-2 border-b border-surface-border px-2 py-1">
            <div className="flex min-w-0 items-baseline gap-2">
              <h2 className="shrink-0 text-data-md font-semibold text-slate-100">Pattern alerts</h2>
              <span className="truncate text-data-xs tabular-nums text-slate-300">
                {!hasLoaded && !loading
                  ? "Loading…"
                  : !hasLoaded
                    ? "Load results or run a scan"
                    : groupBySector && sectorGroups.length
                      ? `${stocks.length.toLocaleString()} stocks · ${total.toLocaleString()} alerts · ${sectorGroups.length} sectors · ${tradeDate}`
                      : `${stocks.length.toLocaleString()} stocks · ${total.toLocaleString()} alerts · ${tradeDate}`}
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-1 text-data-xs text-slate-300">
              {groupBySector && sectorGroups.length > 1 && (
                <button
                  type="button"
                  onClick={() =>
                    setCollapsedSectors(
                      allSectorsCollapsed ? new Set() : new Set(sectorGroups.map((group) => group.sector)),
                    )
                  }
                  className="rounded border border-surface-border px-1.5 leading-5 hover:text-slate-100"
                >
                  {allSectorsCollapsed ? "Expand all" : "Collapse all"}
                </button>
              )}
              <button
                type="button"
                aria-pressed={groupBySector}
                onClick={() => setGroupBySector((value) => !value)}
                title="Group the alerts by sector"
                className={`rounded border px-1.5 leading-5 ${
                  groupBySector
                    ? "border-accent/50 bg-accent/15 text-sky-200"
                    : "border-surface-border hover:text-slate-100"
                }`}
              >
                By sector
              </button>
            </div>
            {hasLoaded && totalPages > 1 && !groupBySector && (
              <div className="flex shrink-0 items-center gap-1 text-data-xs text-slate-300">
                <button
                  type="button"
                  disabled={page <= 0 || loading}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  className="rounded border border-surface-border px-1.5 leading-5 disabled:opacity-40"
                  aria-label="Previous page"
                >
                  ‹
                </button>
                <span className="tabular-nums">
                  {page + 1}/{totalPages}
                </span>
                <button
                  type="button"
                  disabled={page + 1 >= totalPages || loading}
                  onClick={() => setPage((p) => p + 1)}
                  className="rounded border border-surface-border px-1.5 leading-5 disabled:opacity-40"
                  aria-label="Next page"
                >
                  ›
                </button>
              </div>
            )}
          </div>

          <div className="min-h-0 flex-1 overflow-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>
                    Ticker
                    <span className="ml-1 font-normal normal-case" title="F&O stocks marked with ★">
                      ★
                    </span>
                  </th>
                  <th title="Pattern · status · timing">Pattern / signal</th>
                  <th className="text-right" title="Return over the 20 sessions before the signal">20d</th>
                  <th className="text-right" title="Signal-day move">Move</th>
                  <th
                    className="text-right"
                    title="Pattern score; below it, how often similar past alerts went up 2×ATR before falling 1×ATR (↑), or the reverse (↓), within 20 sessions"
                  >
                    Score
                  </th>
                </tr>
              </thead>
              <tbody>
                {loading && rows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-4 text-center text-slate-400">
                      Loading…
                    </td>
                  </tr>
                ) : !hasLoaded && !loading ? (
                  <tr>
                    <td colSpan={5} className="py-4 text-center text-slate-400">
                      Loading scan results…
                    </td>
                  </tr>
                ) : rows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-3 text-center text-slate-300">
                      {noScanForDate ? (
                        <div className="space-y-2">
                          <p>No scan for {tradeDate}. Click Run scan first.</p>
                          <button
                            type="button"
                            onClick={handleRunScan}
                            disabled={scanRunning}
                            className="inline-flex items-center gap-1 rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1 font-medium text-sky-200"
                          >
                            <DocumentScannerIcon sx={{ fontSize: 12 }} />
                            Run scan
                          </button>
                        </div>
                      ) : scanHadNoAlerts ? (
                        <p>
                          Scan completed for {tradeDate} with no pattern alerts. Try an earlier scan
                          date (marked on the calendar) or run a new scan.
                        </p>
                      ) : filteredOutAllAlerts ? (
                        <p>
                          Scan found {scanAlertsCount.toLocaleString()} alerts on {tradeDate}, but
                          none match these filters. Lower min score or clear filters in Advanced.
                        </p>
                      ) : (
                        "No matches for these filters"
                      )}
                    </td>
                  </tr>
                ) : (
                  groupBySector ? (
                    sectorGroups.map((group) => {
                      const collapsed = collapsedSectors.has(group.sector);
                      return (
                        <SectorGroupRows
                          key={group.sector}
                          group={group}
                          collapsed={collapsed}
                          onToggle={() => toggleSectorCollapsed(group.sector)}
                          renderRow={renderRow}
                        />
                      );
                    })
                  ) : (
                    pageStocks.map(renderRow)
                  )
                )}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel mobile-pane flex min-h-0 min-w-0 flex-1 flex-col gap-1 p-1 lg:col-start-2 lg:row-start-1">
          {selectedRow ? (
            <details className="group shrink-0 rounded-md border border-surface-border bg-surface/40">
              <summary className="flex cursor-pointer list-none flex-wrap items-center gap-1.5 px-2 py-1 text-data-sm text-slate-200 [&::-webkit-details-marker]:hidden">
                <TrendingUp className="h-3.5 w-3.5 text-accent" />
                <span className="inline-flex items-center gap-1">
                  <span className="ticker">{selectedRow.ticker}</span>
                  <FnoStarMark show={fnoSymbolSet.has(selectedRow.ticker)} />
                </span>
                <StatusBadge status={signalStatus(selectedRow)} />
                <TimingBadge timing={timingClassFromRow(selectedRow)} />
                <span className="text-slate-300">{SCANNER_PATTERN_LABELS[selectedRow.pattern_type]}</span>
                <span className={`num ${pctTone(selectedMovePct)}`}>
                  {formatSignalMovePct(selectedMovePct)}
                </span>
                <span className="num text-slate-100" title="Score">
                  {formatScore(selectedRow.score)}
                </span>
                {foSyncing ? (
                  <span className="inline-flex items-center gap-1 text-data-xs text-sky-200">
                    <RefreshCw className="h-3 w-3 animate-spin" />
                    F&O sync
                  </span>
                ) : null}
                {selectedWhy ? (
                  <span className="ml-auto text-data-xs text-sky-300 group-open:hidden">Why ▸</span>
                ) : null}
                {selectedWhy ? (
                  <span className="ml-auto hidden text-data-xs text-sky-300 group-open:inline">Why ▾</span>
                ) : null}
              </summary>
              {selectedWhy ? (
                <p className="max-h-28 overflow-y-auto border-t border-surface-border px-2 py-1.5 text-data-sm leading-relaxed text-slate-200">
                  {selectedWhy}
                </p>
              ) : null}
            </details>
          ) : null}
          {selectedRow?.plan ? <TradePlanStrip plan={selectedRow.plan} /> : null}
          {chartError && (
            <div className="flex shrink-0 items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-data-sm text-amber-100">
              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
              <span>{chartError}</span>
            </div>
          )}
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            <div className="min-h-[220px] flex-1">
              <TimelineStockChart
                symbol={selectedRow?.ticker ?? ""}
                companyName={selectedRow?.company_name}
                sector={chartSector}
                marketCap={chartMarketCap}
                source={chartSource}
                history={chartHistory}
                highlightDate={selectedRow?.trade_date ?? tradeDate}
                highlightMovePct={selectedMovePct}
                loading={chartLoading}
                fillHeight
                tailVisibleRange
                vcpOverlay={vcpOverlay}
                priceLevels={selectedPlanLevels}
              />
            </div>
          </div>
        </section>

        {showFundamentals && (
          <section className="mobile-pane flex min-h-0 min-w-0 flex-col lg:col-start-2 lg:row-start-2 2xl:col-start-3 2xl:row-start-1">
            {selectedRow ? (
              <StockFundamentalsPanel
                data={fundamentals}
                loading={fundamentalsLoading}
                error={fundamentalsError}
                syncing={fundamentalsSyncing}
                onSync={handleSyncFundamentals}
                compact
                sidebar
              />
            ) : (
              <div className="flex h-full min-h-[12rem] items-center justify-center rounded-lg border border-dashed border-surface-border px-3 text-center text-data-sm text-slate-400">
                Select a stock to view fundamentals
              </div>
            )}
          </section>
        )}
      </div>
    </main>
    {showCompanyNews ? (
      <CompanyNewsSidebar
        ticker={selectedRow?.ticker}
        companyName={selectedRow?.company_name}
        className="h-[min(45vh,26rem)] shrink-0 border-t lg:h-full lg:border-t-0"
      />
    ) : null}

    <MomentumScannerAdvanced
      open={advancedOpen}
      onClose={() => setAdvancedOpen(false)}
      stats={stats}
      tradeDate={tradeDate}
      scanDatesCount={scanDates.length}
      refinedScanDatesCount={refinedScanDates.length}
      scanRunning={scanRunning}
      bootLoading={bootLoading}
      onRunScanMonth={handleRunScanMonth}
      onRunScanLast7={handleRunScanLast7}
      vcpAvailable={selectedRow?.pattern_type === "vcp"}
      showVcpOverlay={showVcpOverlay}
      onToggleVcpOverlay={toggleVcpOverlay}
      showFundamentals={showFundamentals}
      onToggleFundamentals={toggleFundamentals}
      showCompanyNews={showCompanyNews}
      onToggleCompanyNews={toggleCompanyNews}
      hasLoaded={hasLoaded}
      exportRowsCount={exportRows.length}
      exportJson={exportJson}
      copyingJson={copyingJson}
      copyMessage={copyMessage}
      onCopyJson={handleCopyJson}
      exportJsonOpen={exportJsonOpen}
      setExportJsonOpen={setExportJsonOpen}
      foSyncing={foSyncing}
      foSyncNote={foSyncNote}
    />
    </div>
  );
}
