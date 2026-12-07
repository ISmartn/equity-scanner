import Checkbox from "@mui/material/Checkbox";
import ListItemText from "@mui/material/ListItemText";
import MenuItem from "@mui/material/MenuItem";
import TextField from "@mui/material/TextField";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import {
  FilterReset,
  FilterRow,
  FilterToggle,
  ToolbarDivider,
  filterToggleGroupSx,
} from "@/components/dense";
import { FUNDAMENTALLY_STRONG_TOOLTIP } from "@/lib/fundamentalsMeta";
import { SCANNER_ALL_FILTER, type FnoGroupFilter } from "@/pages/scanner/MomentumScannerAdvanced";

export interface MomentumScannerFiltersProps {
  earlySetupMode: boolean;
  /** The date's alerts by sector (before the sector filter), most alerts first. */
  sectors: Array<{ name: string; count: number }>;
  /** Empty: every sector. */
  selectedSectors: string[];
  setSelectedSectors: (value: string[]) => void;
  fnoGroup: FnoGroupFilter;
  setFnoGroup: (value: FnoGroupFilter) => void;
  triggeredOnly: boolean;
  setTriggeredOnly: (value: boolean) => void;
  setupOnly: boolean;
  setSetupOnly: (value: boolean) => void;
  macroPassOnly: boolean;
  setMacroPassOnly: (value: boolean) => void;
  fundamentallyStrongOnly: boolean;
  setFundamentallyStrongOnly: (value: boolean) => void;
  fundamentalPassOnly: boolean;
  setFundamentalPassOnly: (value: boolean) => void;
  activeCount: number;
  onReset: () => void;
}

export function MomentumScannerFilters(props: MomentumScannerFiltersProps) {
  const {
    earlySetupMode,
    sectors,
    selectedSectors,
    setSelectedSectors,
    fnoGroup,
    setFnoGroup,
    triggeredOnly,
    setTriggeredOnly,
    setupOnly,
    setSetupOnly,
    macroPassOnly,
    setMacroPassOnly,
    fundamentallyStrongOnly,
    setFundamentallyStrongOnly,
    fundamentalPassOnly,
    setFundamentalPassOnly,
    activeCount,
    onReset,
  } = props;

  const lockedTitle = earlySetupMode ? "Locked on in Early setup mode" : undefined;
  const sectorTotal = sectors.reduce((sum, item) => sum + item.count, 0);

  return (
    <FilterRow>
      <ToggleButtonGroup
        exclusive
        value={fnoGroup}
        onChange={(_e, value: FnoGroupFilter | null) => {
          if (value) setFnoGroup(value);
        }}
        sx={filterToggleGroupSx}
        aria-label="Listing"
      >
        <ToggleButton value="all">All listings</ToggleButton>
        <ToggleButton value="fno" title="NSE F&O stocks only">
          F&O ★
        </ToggleButton>
        <ToggleButton value="non_fno" title="Cash / non-F&O stocks only">
          Non-F&O
        </ToggleButton>
      </ToggleButtonGroup>

      <ToolbarDivider />

      <FilterToggle
        label="Triggered"
        selected={earlySetupMode || triggeredOnly}
        disabled={earlySetupMode}
        onChange={setTriggeredOnly}
        title={lockedTitle ?? "Only signals that triggered on this date"}
      />
      <FilterToggle
        label="Setup"
        selected={earlySetupMode || setupOnly}
        disabled={earlySetupMode}
        onChange={setSetupOnly}
        title={lockedTitle ?? "Only signals in a setup state"}
      />
      <FilterToggle
        label="Macro pass"
        selected={macroPassOnly}
        onChange={setMacroPassOnly}
        title="Minervini Stage-2 trend template"
      />
      <FilterToggle
        label="Fund. strong"
        selected={fundamentallyStrongOnly}
        onChange={setFundamentallyStrongOnly}
        title={FUNDAMENTALLY_STRONG_TOOLTIP}
      />
      <FilterToggle
        label="Fund. pass"
        selected={fundamentalPassOnly}
        onChange={setFundamentalPassOnly}
        title="Legacy ROE ≥ 15% and ROCE ≥ 12% gate"
      />

      <ToolbarDivider />

      <TextField
        select
        label="Sectors"
        value={selectedSectors}
        onChange={(e) => {
          const value = e.target.value as unknown as string[] | string;
          const next = typeof value === "string" ? value.split(",") : value;
          setSelectedSectors(next.includes(SCANNER_ALL_FILTER) ? [] : next);
        }}
        slotProps={{
          select: {
            multiple: true,
            displayEmpty: true,
            renderValue: (value) => {
              const picked = value as string[];
              if (!picked.length) return "All sectors";
              return picked.length === 1 ? picked[0] : `${picked.length} sectors`;
            },
            MenuProps: { slotProps: { paper: { sx: { maxHeight: 420 } } } },
          },
          inputLabel: { shrink: true },
        }}
        sx={{ width: 190, flexShrink: 0 }}
        title={selectedSectors.length > 1 ? selectedSectors.join(", ") : undefined}
      >
        <MenuItem value={SCANNER_ALL_FILTER} dense>
          <Checkbox size="small" checked={selectedSectors.length === 0} sx={{ p: 0.25, mr: 1 }} />
          <ListItemText primary="All sectors" />
          <span className="ml-3 tabular-nums text-slate-400">{sectorTotal}</span>
        </MenuItem>
        {sectors.map(({ name, count }) => (
          <MenuItem key={name} value={name} dense>
            <Checkbox size="small" checked={selectedSectors.includes(name)} sx={{ p: 0.25, mr: 1 }} />
            <ListItemText primary={name} />
            <span className="ml-3 tabular-nums text-slate-400">{count}</span>
          </MenuItem>
        ))}
      </TextField>

      <FilterReset count={activeCount} onReset={onReset} />
    </FilterRow>
  );
}
