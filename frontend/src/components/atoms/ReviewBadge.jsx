import { useTheme, alpha, ALPHA } from "../../theme";

/* Marks a file in the Queue that waits for a person's answer on the Review
 * page (QueueItem status manual_review). In the theme's review colour, the
 * one the MANUAL REVIEW status badge uses. Text alone: the word says it, and
 * HeldBadge's drawn symbol is there because a link has no word as short. */
export const ReviewBadge = () => {
    const { type, space, radius, statusColor } = useTheme();
    const color = statusColor.manual_review;
    return (
        <span
        title="Waiting for your answer on the Review page"
        style={{
            display: "inline-flex",
            alignItems: "center",
            padding: `${space.hair}px ${space.xs}px`,
            border: `1px solid ${alpha(color, ALPHA.heavy)}`,
            borderRadius: radius.badge,
            color,
            fontSize: type.size.xs,
            fontFamily: type.family,
            letterSpacing: type.tracking.wide,
            fontWeight: type.weight.bold,
            flexShrink: 0,
        }}
        >
        REVIEW
        </span>
    );
};
