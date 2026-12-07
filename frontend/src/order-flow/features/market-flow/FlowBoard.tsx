import { useCallback, useEffect, useLayoutEffect, useMemo, useState, type ReactNode } from 'react';
import { CapsuleSegmented } from '@/order-flow/components/common/CapsuleSegmented';
import { FlowFocus, FlowFocusContext } from './flowFocus';
import { FlowPopup } from './FlowPopup';
import { FlowSectors } from './FlowSectors';
import { FlowHalf } from './FlowSide';
import type { MarketFlow } from './marketFlowModel';

/** desktop: the board fits the window (≥1100px); tablet and phone scroll the page. */
export type FlowLayout = 'desktop' | 'tablet' | 'phone';
type Panel = 'bullish' | 'bearish';

interface FlowBoardProps {
  flow: MarketFlow | null;
  layout: FlowLayout;
  /** The status line, set in the board's head. */
  status: ReactNode;
  /** The page's own controller, when something outside the board (the notification pane) drives the detail too. */
  focus?: FlowFocus;
}

/**
 * The board: one surface, no chart. On a desktop, the sectors rail on the
 * left and the Bullish half over the Bearish half on the right. A tablet
 * stacks the sectors over the two halves; a phone shows one half at a time.
 *
 * The board holds the focus controller: tiles, sectors, cards and the detail
 * all talk through it, and none of them re-renders the board.
 */
export function FlowBoard({ flow, layout, status, focus: shared }: FlowBoardProps) {
  const own = useMemo(() => new FlowFocus(), []);
  const focus = shared ?? own;
  const [panel, setPanel] = useState<Panel>('bullish');
  const attach = useCallback((node: HTMLDivElement | null) => focus.attach(node), [focus]);

  // A re-dealt board may hold a different stock in a slot: mark the focus again.
  useLayoutEffect(() => { focus.refresh(); }, [focus, flow, panel]);
  // A new window or floor re-deals the sides: nothing stays pinned to a stock that may have moved.
  const win = flow?.window;
  const floor = flow?.floorPct;
  useEffect(() => { focus.clear(); }, [focus, win, floor]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') focus.clear(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [focus]);
  // A click on the board away from a stock, a sector or the detail lets a pinned detail go.
  const onClick = (event: React.MouseEvent) => {
    const target = event.target as HTMLElement;
    if (!target.closest('[data-sym], [data-sector], .mf-popup')) focus.clear();
  };

  const desktop = layout === 'desktop';
  const half = (side: 'bullish' | 'bearish') => (flow
    ? <FlowHalf key={`${side}:${flow.window}`} side={side} stocks={flow[side]} featured={flow.featured[side].slice(0, 2)} holding={flow.featured[side].length === 0 && flow.futures.pending > 0}
      floorPct={flow.floorPct} total={flow[side].length} />
    : <SkeletonHalf side={side} />);
  const sectors = flow ? <FlowSectors sectors={flow.sectors} split={desktop} flow={desktop ? flow : undefined} /> : <div className="mf-sectors is-skeleton" aria-hidden="true" />;
  const popup = flow ? <FlowPopup flow={flow} mode={desktop ? 'half' : 'sheet'} /> : null;

  if (desktop) {
    return (
      <FlowFocusContext.Provider value={focus}>
        <div className="mf-board" data-layout="desktop" data-window={flow?.window} ref={attach} onClick={onClick}>
          <div className="mf-head">{status}</div>
          <div className="mf-side">
            {half('bullish')}
            {half('bearish')}
            {popup}
          </div>
          {/* After the lists in the tab order; placed left of the halves by the grid. */}
          <div className="mf-rail">{sectors}</div>
        </div>
      </FlowFocusContext.Provider>
    );
  }

  const switcher = (
    <CapsuleSegmented<Panel>
      options={[{ value: 'bullish', label: flow ? `Bullish ${flow.bullish.length}` : 'Bullish' }, { value: 'bearish', label: flow ? `Bearish ${flow.bearish.length}` : 'Bearish' }]}
      value={panel} onChange={setPanel} ariaLabel="Board panel" groupId="flow-panel" fill className="mf-switch" />
  );
  return (
    <FlowFocusContext.Provider value={focus}>
      <div className="mf-board" data-layout={layout} data-window={flow?.window} ref={attach} onClick={onClick}>
        <div className="mf-head">{status}</div>
        <section className="mf-chartwrap" aria-label="Sectors">{sectors}</section>
        {layout === 'phone' && switcher}
        {(layout === 'tablet' || panel === 'bullish') && half('bullish')}
        {(layout === 'tablet' || panel === 'bearish') && half('bearish')}
        {popup}
      </div>
    </FlowFocusContext.Provider>
  );
}

/** A half before anything is read: the same frame, quiet blocks for the tiles and cards. */
function SkeletonHalf({ side }: { side: 'bullish' | 'bearish' }) {
  return (
    <section className={`mf-half is-${side} is-skeleton`} aria-label={side === 'bullish' ? 'Bullish' : 'Bearish'}>
      <header className="mf-half__head"><h2 className="mf-half__title"><span className={`mf-tone is-${side}`}>{side === 'bullish' ? 'Bullish' : 'Bearish'}</span></h2></header>
      <div className="mf-tiles" aria-hidden="true">{Array.from({ length: 12 }, (_, i) => <span key={i} className="mf-tile is-skeleton" />)}</div>
      <div className="mf-featured" aria-hidden="true"><div className="mf-card is-holding" /><div className="mf-card is-holding" /></div>
    </section>
  );
}
