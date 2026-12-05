import { useTheme } from "../../theme";
import { LanguageReviewSection } from "./LanguageReviewSection";
import { SettingName } from "../atoms/SettingText";

/* ═══════════════════════════════════════════════════════════════════════════
 * SUBTITLE LANGUAGE REVIEW SECTION
 *
 * Every row here originates from an undefined ("und") tag rather than a
 * defined-but-wrong one: a track Fix Undefined Subtitle Language Tags left
 * for a person (every untagged subtitle under Always ask, and under Always
 * fix every one in a file with more than one), as the blurb below says.
 * That is the substantive difference from the audio list; the mechanics are
 * identical and live in LanguageReviewSection.
 ═══════════════════════════════════════════════════════════════════════════ */
export const SubtitleLanguageReviewSection = (props) => {
  const { palette } = useTheme();
  return (
    <LanguageReviewSection
      {...props}
      endpoint="/api/subtitle-language-review/"
      /* The established subtitle colour in this codebase — the same one the
       * extract_subtitle action badge uses. Read from the palette rather than
       * hardcoded, so it follows the theme like every other colour. */
      accent={palette.cyan}
      glyph="▭"
      heading="SUBTITLE LANGUAGE REVIEW"
      trackNoun="subtitle language"
      filterTitle="Filter by the language tag currently on the subtitle track"
      emptyMessage="No undefined subtitle languages found ✓"
      blurb={
        <>
          Files whose kept subtitle track has an undefined language tag,
          flagged by <SettingName>Fix Undefined Subtitle Language Tags</SettingName>:
          every untagged subtitle under Always ask, and under Always fix
          when a file has more than one.
          These files are already fully processed and playable; this is
          optional. Search a show name to select every flagged episode at
          once, then either set the correct language and reprocess, or
          confirm it&apos;s fine to leave the tag undefined.
        </>
      }
    />
  );
};
