import { memo, useCallback, useLayoutEffect, useRef, useState } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { useBreakpoint } from "../../hooks/useBreakpoint";
import { fmtTime } from "../../utils";
import { useArmedConfirm } from "../../hooks/useArmedConfirm";
import { HeldBadge } from "../atoms/HeldBadge";
import { ReviewBadge } from "../atoms/ReviewBadge";
import { LED } from "../atoms/LED";
import { SettingText } from "../atoms/SettingText";
import { EmptyState } from "../atoms/EmptyState";
import { PanelHeader } from "../layout/PanelHeader";

/* ═══════════════════════════════════════════════════════════════════════════
 * QUEUE ROW
 * Shows per-item ↑ TOP and × buttons on hover. Only waiting items reach
 * this component (the parent filters out processing items), so there's
 * no processing/progress state here.
 *
 * One waiting for its file's other hard links to go (held_for_links) wears a
 * colour and a badge of its own, and has no ↑ TOP: the worker passes it over
 * wherever it stands.
 *
 * One waiting for an answer on the Review page (status manual_review) does
 * too, in the review colour, and has neither button. The worker never takes
 * it, so ↑ TOP is refused, and × on it is the Review page's Skip, which
 * brings the question back at the next scan: that is left to the Review
 * page, where the tracks it is about are shown.
 *
 * Drawn again only when its own props change (memo). Files in review stay
 * listed until someone answers them, so the list can be thousands of rows
 * long, and a running job's progress builds a new list every half second
 * (FFmpeg's progress period): with 2,490 rows every row was drawn again each
 * time, about 230 ms a time, and the page was busy for nearly half of every
 * second a job ran. The panel hands it handlers that never change (see
 * QueuePanel), or memo would see new ones on every render.
 ═══════════════════════════════════════════════════════════════════════════ */
const QueueRow = memo(function QueueRow({ item, onSelect, onDismiss, onPrioritize, hasHover }) {
    const { palette, type, space, radius, size, surface, statusColor } = useTheme();
    const [hover, setHover] = useState(false);
    const f = item.file || {};
    const held = item.held_for_links;
    const review = item.status === "manual_review";
    const reviewColor = statusColor.manual_review;

    const stopProp = (fn) => (e) => { e.stopPropagation(); fn(); };

    /* Revealed on hover to keep the row quiet — but only where hovering is
     * possible. On a touch device there is no hover, so these sat at
     * opacity 0 permanently and the two per-row actions could not be
     * reached at all. Worse than invisible: opacity 0 still takes pointer
     * events, so they remained tappable, two unlabelled hit targets inside
     * the row's own tap area. A stray tap dismissed a queue item or
     * reordered the queue with nothing on screen to explain it.
     *
     * hasHover is a capability, not a width — a tablet with a trackpad
     * hovers and a narrow desktop window hovers, so isMobile is the wrong
     * question. pointerEvents follows visibility so an invisible control
     * is never clickable either. */
    const shown = hover || !hasHover;
    const actionBtn = (label, color, fn, title) => (
        <button
        onClick={stopProp(fn)}
        // title is a tooltip and never surfaces on touch; the visible label
        // is "×" on one of these, which reads as nothing useful aloud. The
        // title text is already a full description, so it doubles as the
        // accessible name.
        aria-label={title}
        title={title}
        style={{
            background: "none",
            border: `1px solid ${alpha(color, ALPHA.heavy)}`,
                                                    borderRadius: radius.sm,
                                                    color,
                                                    fontSize: type.size.xs,
                                                    fontFamily: type.family,
                                                    letterSpacing: type.tracking.normal,
                                                    padding: `${space.hair}px ${space.xs}px`,
                                                    cursor: "pointer",
                                                    flexShrink: 0,
                                                    opacity: shown ? 1 : 0,
                                                    pointerEvents: shown ? "auto" : "none",
                                                    transition: "opacity 0.1s",
        }}
        >
        {label}
        </button>
    );

    return (
        /* A plain div. It was <button>, then a div with role="button" —
         * both wrong for the same reason, which the second attempt missed:
         * a <button> may not contain interactive content, and ARIA gives
         * role="button" the identical restriction (it is "children
         * presentational", so descendant semantics are discarded). Either
         * way the ↑ TOP and × buttons inside were flattened and unreachable.
         * Removing the nested <button> tags fixed the HTML validity and left
         * the accessibility problem exactly where it was.
         *
         * The row keeps its onClick purely as a mouse convenience — a large
         * hit target. The keyboard-reachable control is the filename button
         * below, which sits alongside the two action buttons rather than
         * wrapping them, so all three are real, focusable and named. */
        <div
        onClick={() => onSelect(item)}
        onMouseEnter={() => setHover(true)}
        onMouseLeave={() => setHover(false)}
        style={{
            display: "block",
            width: "100%",
            textAlign: "left",
            padding: `${space.md}px ${space.xl}px`,
            background: hover ? surface.rowHoverBg
                : held ? alpha(palette.cyan, ALPHA.subtle)
                : review ? alpha(reviewColor, ALPHA.subtle) : "transparent",
            borderTop: "none",
            borderRight: "none",
            borderBottom: `1px solid ${palette.border}`,
            borderLeft: "none",
            cursor: "pointer",
            fontFamily: type.family,
        }}
        >
        {/* Row: LED + name + action buttons + time */}
        <div style={{
            display: "flex", alignItems: "center",
            gap: space.xs, marginBottom: space.xxs,
        }}>
        <LED
        color={held ? palette.cyan : (statusColor[item.status] || palette.dim)}
        pulse={false}
        size={size.ledSizeSm}
        />
        {/* The row's keyboard entry point. stopProp so it does not also
            * trigger the row's own mouse handler and open the modal twice. */}
            <button
            onClick={stopProp(() => onSelect(item))}
            title="Show details"
            style={{
                color: held || review ? palette.muted : palette.text,
            fontSize: type.size.base,
            fontWeight: type.weight.medium,
            flex: 1,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
            minWidth: 0,
            textAlign: "left",
            background: "none",
            border: "none",
            padding: 0,
            cursor: "pointer",
            fontFamily: type.family,
            }}>
            {f.filename || "—"}
            </button>

            {held && <HeldBadge />}
            {review && <ReviewBadge />}

            {/* Per-row actions, for a pending item */}
            <div style={{ display: "flex", gap: space.xxs, alignItems: "center" }}>
            {!held && !review && actionBtn("↑ TOP", palette.amber, () => onPrioritize(item), "Move to top of queue")}
            {!review && actionBtn("×", palette.red, () => onDismiss(item), "Remove from queue")}
            </div>

            <span style={{ color: palette.dim, fontSize: type.size.xs, flexShrink: 0 }}>
            {fmtTime(item.created_at)}
            </span>
            </div>

            {/* Reason */}
            <div style={{
                color: palette.muted,
            fontSize: type.size.sm,
            paddingLeft: space.xl,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
            }}>
            <SettingText text={item.reason || "—"} />
            </div>
            </div>
    );
});

/* ═══════════════════════════════════════════════════════════════════════════
 * QUEUE PANEL
 ═══════════════════════════════════════════════════════════════════════════ */
export const QueuePanel = ({ items, onSelect, onDismiss, onClear, onPrioritize }) => {
    const { palette, type, space, radius } = useTheme();
    // Resolved once here rather than per row: a long queue would otherwise
    // register a media-query listener for every visible item.
    const { hasHover } = useBreakpoint();
    const [search,     setSearch]     = useState("");
    // The rows get handlers that stay the same from render to render and
    // call whatever this panel was given last: App passes new functions on
    // every render, and a row given them would be drawn again every time.
    const handlers = useRef({ onSelect, onDismiss, onPrioritize });
    useLayoutEffect(() => { handlers.current = { onSelect, onDismiss, onPrioritize }; });
    const select     = useCallback(item => handlers.current.onSelect(item), []);
    const dismiss    = useCallback(item => handlers.current.onDismiss(item), []);
    const prioritize = useCallback(item => handlers.current.onPrioritize(item), []);
    // Two clicks, disarming itself after CONFIRM_MS: see useArmedConfirm.
    const { armed: clearArmed, arm: armClear, disarm: disarmClear } = useArmedConfirm();

    // Every item here is waiting: /api/queue/ returns pending, manual-review
    // and processing rows, and useAppData's pendingQueue strips the
    // processing ones before this panel sees them. CLEAR QUEUE takes pending
    // rows only (queue.clear_pending), so it is offered only when there is
    // one: with reviews alone it answered "Queue is already empty" and left
    // every row in place.
    const pendingCount = items.filter(i => i.status === "pending").length;
    const heldCount    = items.filter(i => i.held_for_links).length;
    const reviewCount  = items.filter(i => i.status === "manual_review").length;
    const counted = heldCount || reviewCount
        ? [items.length,
           heldCount && `${heldCount} held`,
           reviewCount && `${reviewCount} review`].filter(Boolean).join(" · ")
        : items.length;
    const filtered     = search.trim()
    ? items.filter(i =>
    (i.file?.filename || "").toLowerCase().includes(search.trim().toLowerCase())
    )
    : items;

    const handleClear = () => {
        if (!clearArmed) {
            armClear();
        } else {
            disarmClear();
            onClear();
        }
    };

    const right = pendingCount > 0 ? (
        <button
        onClick={handleClear}
        title={clearArmed ? "Click again to confirm" : "Remove all pending items from queue"}
        style={{
            padding: `${space.hair}px ${space.md}px`,
            background: clearArmed ? alpha(palette.red, ALPHA.medium) : "transparent",
                                      border: `1px solid ${clearArmed ? palette.red : palette.border}`,
                                      borderRadius: radius.sm,
                                      color: clearArmed ? palette.red : palette.dim,
                                      fontSize: type.size.xs,
                                      fontFamily: type.family,
                                      letterSpacing: type.tracking.wide,
                                      cursor: "pointer",
                                      transition: "all 0.15s",
        }}
        >
        {clearArmed ? "CONFIRM CLEAR" : "CLEAR QUEUE"}
        </button>
    ) : null;

    return (
        <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
        <PanelHeader
        label="QUEUE"
        count={search.trim() ? `${filtered.length}/${items.length}` : counted}
        right={right}
        />

        {/* Search */}
        {items.length > 0 && (
            <div style={{
                padding: `${space.xs}px ${space.lg}px`,
                borderBottom: `1px solid ${palette.border}`,
                flexShrink: 0,
            }}>
            <input
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder="Filter by filename…"
            style={{
                width: "100%",
                padding: `${space.xxs}px ${space.sm}px`,
                background: palette.bg,
                border: `1px solid ${palette.border}`,
                borderRadius: radius.sm,
                color: palette.text,
                fontSize: type.size.md,
                fontFamily: type.family,
            }}
            />
            </div>
        )}

        <div style={{ flex: 1, overflowY: "auto" }}>
        {items.length === 0 ? (
            <EmptyState msg="Queue is empty" />
        ) : filtered.length === 0 ? (
            <EmptyState msg={`No items match "${search}"`} />
        ) : (
            filtered.map(item => (
                <QueueRow
                key={item.id}
                item={item}
                onSelect={select}
                onDismiss={dismiss}
                onPrioritize={prioritize}
                hasHover={hasHover}
                />
            ))
        )}
        </div>
        </div>
    );
};
