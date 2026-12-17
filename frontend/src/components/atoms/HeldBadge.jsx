import { useTheme, alpha, ALPHA } from "../../theme";

/* Marks a queued item that waits for its file's other hard links to go
 * (app/core/hard_links.py). The link is drawn rather than typed: the bundled
 * fonts have no such symbol, so a typed one would come from whatever font the
 * device falls back to (symbolFont.test.js). */
export const HeldBadge = () => {
    const { palette, type, space, radius } = useTheme();
    return (
        <span
        title="Waiting for this file's other hard link to go, usually a download that is still seeding"
        style={{
            display: "inline-flex",
            alignItems: "center",
            gap: space.xxs,
            padding: `${space.hair}px ${space.xs}px`,
            border: `1px solid ${alpha(palette.cyan, ALPHA.heavy)}`,
            borderRadius: radius.badge,
            color: palette.cyan,
            fontSize: type.size.xs,
            fontFamily: type.family,
            letterSpacing: type.tracking.wide,
            fontWeight: type.weight.bold,
            flexShrink: 0,
        }}
        >
        <svg
        aria-hidden="true" width="1.1em" height="1.1em" viewBox="0 0 24 24"
        fill="none" stroke="currentColor" strokeWidth="2.5"
        strokeLinecap="round" strokeLinejoin="round"
        >
        <path d="M10 14a5 5 0 0 0 7.1 0l3-3a5 5 0 0 0-7.1-7.1l-1.5 1.5" />
        <path d="M14 10a5 5 0 0 0-7.1 0l-3 3a5 5 0 0 0 7.1 7.1l1.5-1.5" />
        </svg>
        HELD
        </span>
    );
};
