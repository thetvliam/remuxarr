import { useTheme, alpha, ALPHA } from "../../theme";

/* ═══════════════════════════════════════════════════════════════════════════
 * SETTING TEXT
 * Text from the server in which a setting's name is marked, shown with each
 * name as a chip so it reads as a setting rather than as part of the
 * sentence. "Turn on Prefer MP4 Container to convert it" left people unsure
 * that Prefer MP4 Container was something they could turn on.
 *
 * The marked form is the label between U+27E6 and U+27E7:
 * "Turn on ⟦Prefer MP4 Container⟧ to convert it." It is written where the
 * sentence is written, so a name is marked because the sentence means the
 * setting, not because some words happen to match a label. The server
 * writes it through mark() in app/core/setting_refs.py; text stored before
 * marking began has no brackets and shows plain. Text the page writes
 * itself names a setting with SettingName, or with the marked form where it
 * is a string such as a toast's message. tests/test_setting_refs.py fails
 * when a name marked in either place is not a current setting label.
 *
 * Those brackets because nothing else in a reason uses them: square
 * brackets already hold language codes ("Drop audio [ger]"), and quotes
 * hold patterns and file names. File names, patterns and a file's own tags
 * go into reasons as they are, unescaped, so a file whose name holds
 * ⟦something⟧ would show "something" as a chip. That is cosmetic, and
 * escaping every value that goes into a reason would cost far more.
 *
 * A bracket with no partner, or an empty pair, is shown as it is: half a
 * marker is not a setting's name.
 ═══════════════════════════════════════════════════════════════════════════ */

const MARKED = /⟦([^⟦⟧]+)⟧/g;

/** text split into pieces, each { text, setting }, in order. A piece with
 *  setting true is a setting's name, without its brackets. */
export function splitSettingRefs(text) {
  const whole = String(text);
  const pieces = [];
  let from = 0;
  for (const match of whole.matchAll(MARKED)) {
    if (match.index > from) pieces.push({ text: whole.slice(from, match.index), setting: false });
    pieces.push({ text: match[1], setting: true });
    from = match.index + match[0].length;
  }
  if (from < whole.length) pieces.push({ text: whole.slice(from), setting: false });
  return pieces;
}

/**
 * A setting's name as a chip: the text colour, on an amber tint with an
 * amber outline, amber being the colour the Settings page gives a setting's
 * label while it is pointed at or open.
 *
 * The text colour rather than amber, because the chip sits in lines of
 * other colours. Amber text on this tint measured 3.7:1 against the red
 * tint of a Drop line in Dawn, and amber text without a chip could not be
 * told from the amber of an Excluded Files reason at all; the text colour
 * measured 10:1 or more in every theme and place, dim History lines
 * included.
 *
 * The outline is an inset shadow, which takes no room. The chip changes no
 * line's height: measured in Chromium in all six themes at 1280 and 390
 * pixels wide, in History, the detail window and Excluded Files. nowrap
 * because a chip that breaks across two lines draws two boxes that read as
 * two settings, which happened in Terminal and Paper at 390.
 * The padding is in em so it follows each place's font size.
 */
export const SettingName = ({ children }) => {
  const { palette, radius } = useTheme();
  return (
    <span style={{
      color: palette.text,
      background: alpha(palette.amber, ALPHA.low),
      boxShadow: `inset 0 0 0 1px ${alpha(palette.amber, ALPHA.heavy)}`,
      borderRadius: radius.badge,
      padding: "0 0.3em",
      whiteSpace: "nowrap",
    }}>
    {children}
    </span>
  );
};

/** text with each marked setting name shown as a SettingName. */
export const SettingText = ({ text }) => {
  if (text === null || text === undefined) return null;
  return splitSettingRefs(text).map((piece, i) =>
    piece.setting ? <SettingName key={i}>{piece.text}</SettingName> : piece.text);
};
