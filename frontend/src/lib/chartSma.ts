import type { IChartApi, ISeriesApi, LineData, Time } from "lightweight-charts";

/** Simple moving averages drawn on every price chart, shortest first. */
export const SMA_LINES = [
  { period: 20, color: "#2dd4bf" },
  { period: 50, color: "#f472b6" },
  { period: 100, color: "#a3e635" },
  { period: 200, color: "#818cf8" },
] as const;

export interface SmaBar {
  time: Time;
  close: number;
}

/** SMA of closes; the first point lands on the bar that completes the first full window. */
export function smaLineData(bars: readonly SmaBar[], period: number): LineData[] {
  const points: LineData[] = [];
  let sum = 0;
  for (let i = 0; i < bars.length; i += 1) {
    sum += bars[i].close;
    if (i >= period) sum -= bars[i - period].close;
    if (i >= period - 1) points.push({ time: bars[i].time, value: sum / period });
  }
  return points;
}

export interface SmaOverlay {
  setBars(bars: readonly SmaBar[]): void;
  remove(): void;
}

/** Adds the SMA 20/50/100/200 lines to a chart's main price scale; feed them the candles with `setBars`. */
export function addSmaOverlay(chart: IChartApi): SmaOverlay {
  const lines: Array<{ period: number; series: ISeriesApi<"Line"> }> = SMA_LINES.map(({ period, color }) => ({
    period,
    series: chart.addLineSeries({
      color,
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: false,
      title: `SMA ${period}`,
    }),
  }));
  return {
    setBars(bars) {
      for (const { period, series } of lines) series.setData(smaLineData(bars, period));
    },
    remove() {
      for (const { series } of lines) chart.removeSeries(series);
    },
  };
}
