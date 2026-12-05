import { useTheme } from "../../theme";
import { LanguageReviewSection } from "./LanguageReviewSection";
import { SettingName } from "../atoms/SettingText";

/* ═══════════════════════════════════════════════════════════════════════════
 * AUDIO LANGUAGE REVIEW SECTION
 *
 * Two kinds of row, told apart by AudioLanguageFlag.origin: an untagged
 * track that Fix Undefined Audio Language Tags left for a person (every one
 * under Always Ask, and under Always Fix any it does not tag), whether or
 * not the file has audio in a kept language; and, in a file with no audio
 * in Keep Audio Languages, a kept track tagged with another language. The
 * subtitle list only ever holds the first kind.
 *
 * The blurb used to describe only the second kind, so untagged tracks were
 * listed under a description that spoke only of wrong tags. The two come
 * from decision.undefined_audio_flags and decision.audio_language_mismatch.
 *
 * Distinct from the manual-review list above it: files here are already fully
 * processed and playable, so this is purely an optional correction workflow.
 *
 * All the mechanics live in LanguageReviewSection. This file is the
 * configuration and the copy, which is the whole of what makes this list
 * different from the subtitle one.
 ═══════════════════════════════════════════════════════════════════════════ */
export const AudioLanguageReviewSection = (props) => {
  const { palette } = useTheme();
  return (
    <LanguageReviewSection
      {...props}
      endpoint="/api/audio-language-review/"
      accent={palette.blue}
      glyph="♪"
      heading="AUDIO LANGUAGE REVIEW"
      trackNoun="audio language"
      filterTitle="Filter by the language tag currently on the file"
      emptyMessage="No untagged or mismatched audio found ✓"
      blurb={
        <>
          Files with an audio track whose language needs a look: an untagged
          track, flagged by <SettingName>Fix Undefined Audio Language Tags</SettingName> (every
          one under Always ask, and under Always fix any it doesn&apos;t tag),
          or, in a file with no audio
          in <SettingName>Keep Audio Languages</SettingName>, a track tagged
          with another language, e.g. an English show mistagged as Dutch.
          These files are already fully processed and playable; this is
          optional. Search a show name to select every flagged episode at
          once, then either set the correct language and reprocess, or
          confirm the current tag is correct (genuinely foreign-language
          content, or a track that&apos;s fine untagged) to stop it being
          flagged again.
        </>
      }
    />
  );
};
