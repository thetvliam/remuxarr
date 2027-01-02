import { useEffect, useRef } from "react";
import { useTheme, alpha, ALPHA, LAYER } from "../theme";
import { fmtSize, fmtDur, formatBytesSaved } from "../utils";
import { StatusBadge } from "./atoms/StatusBadge";
import { ActionBadge } from "./atoms/ActionBadge";
import { HeldBadge } from "./atoms/HeldBadge";
import { Stat } from "./atoms/Stat";
import { Btn } from "./atoms/Btn";
import { SettingText } from "./atoms/SettingText";
import { useArmedConfirm } from "../hooks/useArmedConfirm";

/* ═══════════════════════════════════════════════════════════════════════════
 * DETAIL MODAL
 * Opens when clicking any item in the Queue or History panels.
 * Shows: file metadata · reason for queuing · full planned-actions list.
 * Escape key closes it.
 *
 * NOTE: deliberately NOT wrapped in React.memo. The parent does two-phase
 * loading — opens with basic item data immediately, then enriches it with
 * a second fetch that includes planned_actions. An unoptimised component
 * re-renders correctly on every prop change; memoising this with default
 * shallow comparison risks the enriched data silently failing to render.
 ═══════════════════════════════════════════════════════════════════════════ */
export const DetailModal = ({ item, onClose, onRetry, retryLabel = "RETRY", onDismiss, onAskAgain, onOpenReview, dryRun = false, isMobile = false }) => {
  const { palette, type, space, radius, size, surface, actionCfg, statusColor } = useTheme();

  /* Ask again forgets every answer and confirmation stored for the file,
   * and nothing brings them back short of answering again, so it takes two
   * clicks, as the Settings actions that cannot be undone do. */
  const { armed: askArmed, arm: armAsk, disarm: disarmAsk } = useArmedConfirm();
  const askAgain = () => {
    if (!askArmed) { armAsk(); return; }
    disarmAsk();
    onAskAgain();
  };
  /* Read through a ref so the listener is registered once. App passes
   * onClose as an inline arrow, so [onClose] re-ran this on every App
   * render — several times a second while a job is running — removing and
   * re-adding the listener each time. Harmless as written, but it is the
   * same shape that made the unsaved-changes dialog steal focus, and this
   * one is about to grow focus handling of its own. */
  const onCloseRef = useRef(onClose);
  useEffect(() => { onCloseRef.current = onClose; });

  const panelRef = useRef(null);

  /* The same treatment the unsaved-changes dialog got. That one is rarely
   * seen; this is the modal users open constantly, and it had none of it —
   * no role, so it was announced as an anonymous div; no focus handling, so
   * focus stayed on the row behind it and Tab walked straight out into a
   * list the modal is covering; and no scroll lock, so scrolling inside it
   * chained to the page underneath once it hit the end. */
  useEffect(() => {
    const handler = (e) => {
      if (e.key === "Escape") { onCloseRef.current(); return; }
      if (e.key !== "Tab") return;
      // A disabled button cannot take focus. Counted as the last one, it was
      // never the one with focus, and Tab went on to the page behind.
      const focusable = panelRef.current?.querySelectorAll(
        'button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
      if (!focusable?.length) return;
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    window.addEventListener("keydown", handler);

    const previouslyFocused = document.activeElement;
    panelRef.current?.querySelector("button")?.focus();

    // Body scroll lock. Without it the page behind scrolls once the modal's
    // own content reaches its end, which on mobile leaves the user somewhere
    // else entirely when they close it.
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      window.removeEventListener("keydown", handler);
      document.body.style.overflow = previousOverflow;
      previouslyFocused?.focus?.();
    };
  }, []);

  // App only renders this inside `{modal && ...}`, so item is never null in
  // practice. Kept anyway, and kept HERE: the hooks above run unconditionally,
  // so this cannot move to the top of the component, and without it a caller
  // that ever rendered the modal unconditionally would crash on item.file
  // rather than render nothing.
  if (!item) return null;

  const f       = item.file || {};
  // planned_actions is undefined until the detail fetch returns (the list
  // endpoint omits it to avoid loading actions for every queued item on
  // every poll). null/undefined → still loading; [] → fetched but empty.
  const actions  = item.planned_actions;
  const loading  = actions === undefined || actions === null;
  /* A preview is processed for real only with dry run off: with it on the
   * worker made another preview of it (worker._load_job_data), so the button
   * did nothing and nothing said why. The server refuses it too
   * (queue._retry_with_reprobe). */
  const previewOnly = item.status === "dry_run" && dryRun;
  const topColor = (actions?.length > 0)
  ? (actionCfg[actions[0].action_type]?.text || palette.amber)
  : palette.amber;
  const bs = formatBytesSaved(item.bytes_saved, item.bytes_saved_pct);

  return (
    <div
    onClick={onClose}
    style={{
      position: "fixed",
      inset: 0,
      // Desktop: dimmed backdrop centred over content.
      // Mobile: solid background — the sheet fills the full screen so
      // there's nothing to blur behind it.
      background: isMobile ? palette.card : surface.modalScrimBg,
      display: "flex",
      alignItems: isMobile ? "flex-start" : "center",
      justifyContent: "center",
      zIndex: LAYER.modal,
      backdropFilter: isMobile ? "none" : "blur(3px)",
    }}
    >
    <div
    ref={panelRef}
    role="dialog"
    aria-modal="true"
    aria-label={`Details: ${f.filename || "file"}`}
    onClick={e => e.stopPropagation()}
    style={{
      background: palette.card,
      borderTop: `${size.accentThin}px solid ${topColor}`,
      borderRight: `1px solid ${palette.border}`,
      borderBottom: `1px solid ${palette.border}`,
      borderLeft: `1px solid ${palette.border}`,
      // Desktop: centred card with max dimensions.
      // Mobile: full-screen — use 100dvh so the browser address bar
      // doesn't cause overflow (dvh accounts for the visible viewport
      // height, unlike vh which can be obscured by the address bar).
      ...(isMobile
      ? {
        width: "100%",
        height: "100dvh",
        maxHeight: "100dvh",
        maxWidth: "none",
        borderRadius: radius.none,
        display: "flex",
        flexDirection: "column",
      }
      : {
        width: "90%",
        maxWidth: 560,
        maxHeight: "82vh",
        display: "flex",
        flexDirection: "column",
        animation: "modalIn 0.15s ease",
      }
      ),
    }}
    >
    {/* Header */}
    <div style={{
      padding: `${space.lg}px ${space.xxl}px`,
      borderBottom: `1px solid ${palette.border}`,
      display: "flex",
      alignItems: "center",
      gap: space.md,
    }}>
    <StatusBadge status={item.status} />
    {item.held_for_links && <HeldBadge />}
    <span style={{
      flex: 1,
      color: palette.text,
      fontSize: type.size.lg,
      fontWeight: type.weight.semibold,
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap",
    }}>
    {f.filename || "—"}
    </span>
    {/* × always visible; on mobile it's the primary close affordance
      since there's no backdrop to tap. */}
      <button
      onClick={onClose}
      aria-label="Close details"
      style={{
        background: "none",
        border: "none",
        color: palette.muted,
        fontSize: isMobile ? size.closeGlyphMobile : size.closeGlyph,
        cursor: "pointer",
        lineHeight: type.leading.none,
        padding: isMobile ? `0 ${space.xxs}px` : `0 ${space.hair}px`,
        fontFamily: type.family,
      }}
      >
      ×
      </button>
      </div>

      {/* File meta row */}
      <div style={{
        padding: `${space.lg}px ${space.xxl}px`,
        borderBottom: `1px solid ${palette.border}`,
        display: "flex",
        gap: space.huge,
        flexWrap: "wrap",
      }}>
      <Stat label="SIZE"      value={fmtSize(f.size)} />
      <Stat label="DURATION"  value={fmtDur(f.duration)} />
      <Stat label="CONTAINER" value={(f.container || "").toUpperCase() || "—"} />
      {/* Empty on a plan made while there were no setting profiles. A name is
        as it was typed: 32 letters without a space ran past the window on a
        phone. */}
      {item.profile_name && (
        <Stat
        label="PROFILE"
        value={<span style={{ overflowWrap: "anywhere" }}>{item.profile_name}</span>}
        />
      )}
      {bs?.isPositive && (
        <Stat
        label="SAVED"
        value={`−${bs.sizeText} (${bs.pctDisplay}%)`}
        color={palette.green}
        />
      )}
      {bs?.isNegative && (
        <Stat
        label="OVERHEAD"
        value={`+${bs.sizeText}`}
        color={palette.dim}
        />
      )}
      </div>

      {/* Reason */}
      <div style={{ padding: `${space.md}px ${space.xxl}px`, borderBottom: `1px solid ${palette.border}` }}>
      <div style={{ color: palette.dim, fontSize: type.size.xs, letterSpacing: type.tracking.wider, marginBottom: space.xs }}>
      REASON
      </div>
      <div style={{ color: palette.text, fontSize: type.size.md, lineHeight: type.leading.relaxed }}>
      <SettingText text={item.reason || "No reason recorded"} />
      </div>
      {/* Said in full here, as the badge explains itself only in a tooltip,
        which a phone never shows. */}
      {item.held_for_links && (
        <div style={{ color: palette.cyan, fontSize: type.size.md, lineHeight: type.leading.relaxed, marginTop: space.xs }}>
        Held: this file has another hard link, usually a download that is
        still seeding. It is processed once that link is gone, which Downloads
        Folders in Settings notices within seconds, and a scan whenever it runs.
        </div>
      )}
      {item.status === "manual_review" && (
        <div style={{ color: statusColor.manual_review, fontSize: type.size.md, lineHeight: type.leading.relaxed, marginTop: space.xs }}>
        Waiting for your answer on the Review page.
        </div>
      )}
      </div>

      {/* Planned actions — the key "why" breakdown */}
      <div style={{ flex: 1, overflowY: "auto", padding: `${space.lg}px ${space.xxl}px` }}>
      <div style={{ color: palette.dim, fontSize: type.size.xs, letterSpacing: type.tracking.wider, marginBottom: space.md }}>
      PLANNED ACTIONS
      </div>
      {loading ? (
        <span style={{ color: palette.dim, fontSize: type.size.md }}>Loading…</span>
      ) : actions.length === 0 ? (
        <span style={{ color: palette.muted, fontSize: type.size.md }}>No actions recorded</span>
      ) : (
        actions.map((a, i) => {
          const cfg = actionCfg[a.action_type] || { bg: surface.badgeFallbackBg, border: palette.border };
          return (
            <div
            key={a.order ?? i}
            style={{
              display: "flex",
              alignItems: "flex-start",
              gap: space.md,
              marginBottom: space.sm,
              padding: `${space.sm}px ${space.md}px`,
              background: cfg.bg,
              border: `1px solid ${cfg.border}`,
              borderRadius: radius.sm,
            }}
            >
            <ActionBadge type={a.action_type} />
            <span style={{ color: palette.text, fontSize: type.size.md, lineHeight: type.leading.normal }}>
            <SettingText text={a.description} />
            </span>
            </div>
          );
        })
      )}
      </div>

      {/* Error (failed items only) */}
      {item.error_message && (
        <div style={{
          padding: `${space.md}px ${space.xxl}px`,
          borderTop: `1px solid ${palette.border}`,
          background: surface.errorBg,
        }}>
        <div style={{ color: palette.dim, fontSize: type.size.xs, letterSpacing: type.tracking.wider, marginBottom: space.xs }}>
        ERROR
        </div>
        <div style={{
          color: palette.red,
          fontSize: type.size.sm,
          lineHeight: type.leading.snug,
          maxHeight: 90,
          overflowY: "auto",
          whiteSpace: "pre-wrap",
        }}>
        {item.error_message}
        </div>
        </div>
      )}

      {/* Full path footer */}
      <div style={{
        padding: `${space.sm}px ${space.xxl}px`,
        borderTop: `1px solid ${palette.border}`,
        overflow: "hidden",
      }}>
      <div style={{
        color: palette.dim,
        fontSize: type.size.sm,
        overflow: "hidden",
        textOverflow: "ellipsis",
        whiteSpace: "nowrap",
      }}>
      {f.path || "—"}
      </div>
      </div>

      {/* Action buttons — only shown for terminal states, for Ask again
        * on a file with stored answers, and for a file waiting in review.
        * Wraps, so three buttons with the armed label still fit a phone. */}
      {(onRetry || onDismiss || onAskAgain || onOpenReview) && (
        <div style={{
          padding: `${space.md}px ${space.xxl}px`,
          borderTop: `1px solid ${palette.border}`,
          display: "flex",
          flexWrap: "wrap",
          gap: space.sm,
          justifyContent: "flex-end",
          background: palette.card,
        }}>
        {onRetry && previewOnly && (
          <span id="process-now-reason" style={{ flex: "1 0 100%", textAlign: "right", color: palette.muted, fontSize: type.size.md }}>
          <SettingText text="Turn off ⟦Dry Run Mode⟧ to process this file." />
          </span>
        )}
        {onAskAgain && (
          <Btn
          label={askArmed ? "CLICK AGAIN TO CONFIRM" : "↺ ASK AGAIN"}
          color={palette.amber}
          bg={askArmed ? alpha(palette.amber, ALPHA.medium) : undefined}
          onClick={askAgain}
          />
        )}
        {onDismiss && (
          <Btn label="DISMISS" color={palette.muted} onClick={onDismiss} />
        )}
        {onOpenReview && (
          <Btn label="OPEN REVIEW" color={statusColor.manual_review}
          bg={alpha(statusColor.manual_review, ALPHA.low)} onClick={onOpenReview} />
        )}
        {onRetry && (
          item.status === "dry_run" ? (
            <Btn label="▶ PROCESS NOW" color={palette.green}
            bg={previewOnly ? undefined : alpha(palette.green, ALPHA.low)}
            disabled={previewOnly} describedBy={previewOnly ? "process-now-reason" : undefined}
            onClick={onRetry} />
          ) : (
            <Btn label={`↻ ${retryLabel}`} color={palette.amber} bg={alpha(palette.amber, ALPHA.low)} onClick={onRetry} />
          )
        )}
        </div>
      )}
      </div>
      </div>
  );
};
