import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowClockwiseIcon, PlayIcon, StopIcon } from '@/order-flow/assets/svg/icons';
import { PageBar } from '@/order-flow/components/chrome/PageBar';
import { Button } from '@/order-flow/components/common/Button';
import { CapsuleSegmented } from '@/order-flow/components/common/CapsuleSegmented';
import { useFitScrollerHeight } from '@/order-flow/hooks/useFitScrollerHeight';
import { useMediaQuery } from '@/order-flow/hooks/useMediaQuery';
import type { Underlying } from '@/order-flow/lib/underlyings';
import { FlowBoard, type FlowLayout } from './FlowBoard';
import { FlowFocus } from './flowFocus';
import { FlowSignals, useFlowSignals } from './FlowSignals';
import { FlowStatus } from './FlowStatus';
import { DEFAULT_FLOW_SETTINGS, type FlowSettings } from './marketFlowModel';
import { MomentumContext, useMomentumBoard } from './momentumRR';
import { inUniverse, loadUniverse, saveUniverse, type FlowUniverse } from './nifty50';
import { useMarketFlow } from './useMarketFlow';

/*
 * The workspace stylesheet chain, in the order the other pages import it:
 * the shared tokens (`oi-design` publishes --dash-* and the numeric ramp),
 * this page's own sheet, then the page finish last so it never needs
 * !important.
 */
import '@/order-flow/styles/oi-design-tokens.css';
import './market-flow.css';
import '../underlying/pages-finish.css';

/**
 * Order Flow. Every F&O underlying, read from its future: the sectors on the
 * left, the Bullish half over the Bearish half on the right, each a grid of
 * small tiles ranked by strength and one or two large cards. Hovering a tile
 * opens its detail.
 *
 * The page keeps nothing of its own. The market file and the futures are the
 * Options Scanner's reads (useMarketFlow), the build-up words are the
 * scanner's, the levels are the chain's open interest. The one choice, the
 * NIFTY 50 or every F&O underlying, is remembered in this browser.
 */

/** The board always reads the whole day, every line drawn, at the day's own floor. */
const SETTINGS: FlowSettings = DEFAULT_FLOW_SETTINGS;

interface MarketFlowPageProps {
  universe: Underlying[];
}

const UNIVERSES: Array<{ value: FlowUniverse; label: string; title: string }> = [
  { value: 'nifty50', label: 'Nifty 50', title: 'The NIFTY 50 constituents' },
  { value: 'fno', label: 'All F&O', title: 'Every F&O underlying: stocks and indices' },
];

export function MarketFlowPage({ universe }: MarketFlowPageProps) {
  const [scope, setScope] = useState<FlowUniverse>(loadUniverse);
  const pageRef = useRef<HTMLDivElement>(null);
  const wide = useMediaQuery('(min-width: 1100px)');
  const phone = useMediaQuery('(max-width: 768px)');
  const layout: FlowLayout = wide ? 'desktop' : phone ? 'phone' : 'tablet';
  // A desktop board is the window's height; the other layouts scroll the page.
  const fits = layout === 'desktop';
  useFitScrollerHeight(pageRef, fits);
  useEffect(() => { saveUniverse(scope); }, [scope]);

  const shown = useMemo(() => universe.filter(item => inUniverse(item.symbol, scope)), [universe, scope]);
  const { flow, market, loading, error, provider, futuresRead, futuresTotal, rescan, paused, start, stop, reload } = useMarketFlow(shown, SETTINGS);
  const momentum = useMomentumBoard(paused);
  const signals = useFlowSignals(flow, momentum);
  // One focus for the page: the board's tiles and the notification pane light the same detail.
  const focus = useMemo(() => new FlowFocus(), []);

  const pageActions = (
    <>
      <CapsuleSegmented options={UNIVERSES} value={scope} onChange={setScope} ariaLabel="Underlyings" groupId="flow-universe" size="page" className="ui-flow-universe" />
      <span className="ui-flow-feed" role="group" aria-label="Refresh">
        {paused
          ? <Button size="S" intent="secondary" leadingIcon={<PlayIcon size={14} weight="fill" />} onClick={start} title="Read the market again every minute and the futures every two">Start</Button>
          : <Button size="S" intent="secondary" leadingIcon={<StopIcon size={14} weight="fill" />} onClick={stop} title="Stop reading new data; the board holds what it has">Stop</Button>}
        <Button size="S" intent="secondary" leadingIcon={<ArrowClockwiseIcon size={14} />} onClick={reload} disabled={loading && !error} title="Read the market and every future now">Reload</Button>
      </span>
      <FlowSignals signals={signals} focus={focus} flow={flow} />
    </>
  );

  return (
    <div className="ui-flow oi-design" data-window="day" data-universe={scope} data-layout={layout} data-fit={fits ? 'true' : undefined} ref={pageRef}>
      <h1 className="is-visually-hidden">Order Flow</h1>
      <PageBar current="Order Flow" crumbs={false} className="oi-design ui-flow-pagebar">{pageActions}</PageBar>
      <MomentumContext.Provider value={momentum}>
        <FlowBoard key={scope} focus={focus} flow={flow} layout={layout}
          status={<FlowStatus flow={flow} at={market?.at ?? null} loading={loading} error={error} provider={provider} futuresRead={futuresRead} futuresTotal={futuresTotal} onRescan={rescan} paused={paused} />} />
      </MomentumContext.Provider>
    </div>
  );
}
