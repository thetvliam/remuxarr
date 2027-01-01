#!/usr/bin/env bash
# =============================================================================
#  make_test_library.sh: build a small media library of unusual containers,
#  codecs and tracks for explore.py to run through Remuxarr.
#
#  A set of media files plus a folder layout of copies for the extras /
#  exclude / existing-sidecar / name-collision rules.
#  Every file shows its own name on screen and every track says what it is
#  ("ENG SDH", "GER 550 Hz"), so you can watch or listen to an output and
#  tell which track went where.
#
#  Usage:
#    make_test_library.sh [options] OUTPUT_DIR
#
#  Options:
#    --font FILE        TTF/OTF to embed as the font attachment, style the ASS
#                       tracks with, and draw the on-screen labels in. If left
#                       out, the system is searched (fc-match, then common
#                       paths). The Remuxarr container has no fonts, so pass
#                       one there.
#    --pgs FILE         use a real PGS (.sup) subtitle instead of the one
#                       make_pgs.py generates.
#    --vobsub FILE.idx  use a real VobSub (.idx with its .sub beside it)
#                       instead of converting the PGS to dvd_subtitle.
#    --duration N       seconds per file (default 6, minimum 4).
#    --force            delete OUTPUT_DIR first if it exists.
#
#  Environment: FFMPEG, FFPROBE, PYTHON, MKVMERGE override the binaries used.
#
#  Needs: FFmpeg with libx264, libx265, libvpx-vp9, libopus, libmp3lame,
#  libxvid, and the dovi_rpu bitstream filter (the BtbN 8.1 build the
#  Dockerfile pins has all of them), Python 3 (stdlib only) for the
#  helpers next to this script, and MKVToolNix's mkvmerge for the files
#  which hold what FFmpeg cannot write: regional languages, chapter editions
#  and tag levels.
#
#  The comment on each file below says what it is built to exercise. What
#  Remuxarr does with it depends on the settings, which is why explore.py
#  checks invariants rather than expected outcomes.
# =============================================================================
set -euo pipefail

FFMPEG="${FFMPEG:-ffmpeg}"
FFPROBE="${FFPROBE:-ffprobe}"
PYTHON="${PYTHON:-python3}"
MKVMERGE="${MKVMERGE:-mkvmerge}"
MKVPROPEDIT="${MKVPROPEDIT:-mkvpropedit}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

FONT=""; PGS_IN=""; VOBSUB_IN=""; DUR=6; FORCE=0; OUT=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --font)     FONT="$2"; shift 2 ;;
    --pgs)      PGS_IN="$2"; shift 2 ;;
    --vobsub)   VOBSUB_IN="$2"; shift 2 ;;
    --duration) DUR="$2"; shift 2 ;;
    --force)    FORCE=1; shift ;;
    -h|--help)  sed -n '2,/^# ====/p' "$0"; exit 0 ;;
    -*)         echo "Unknown option: $1" >&2; exit 2 ;;
    *)          OUT="$1"; shift ;;
  esac
done
[[ -n "$OUT" ]] || { echo "Usage: $0 [options] OUTPUT_DIR   (see --help)" >&2; exit 2; }
(( DUR >= 4 )) || { echo "--duration must be at least 4" >&2; exit 2; }

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

# ── Preflight ────────────────────────────────────────────────────────────────
command -v "$FFMPEG"  >/dev/null || die "ffmpeg not found (set FFMPEG=...)"
command -v "$FFPROBE" >/dev/null || die "ffprobe not found (set FFPROBE=...)"
command -v "$PYTHON"  >/dev/null || die "python3 not found (set PYTHON=...)"
command -v "$MKVMERGE" >/dev/null || die "mkvmerge not found (set MKVMERGE=...); the files holding what FFmpeg cannot write need MKVToolNix"
command -v "$MKVPROPEDIT" >/dev/null || die "mkvpropedit not found (set MKVPROPEDIT=...); files 52 and 53 need it"
for helper in make_pgs.py corrupt_aac.py make_chpl.py make_itunes.py make_gab2.py; do
  [[ -f "$SCRIPT_DIR/$helper" ]] || die "$helper must sit next to this script"
done

ENCODERS="$("$FFMPEG" -hide_banner -encoders 2>/dev/null)"
need_encoder() { grep -qE "^ [A-Z.]{6} $1 " <<<"$ENCODERS" || die "this FFmpeg has no '$1' encoder"; }
for e in libx264 libx265 libvpx-vp9 libopus libmp3lame aac ac3 eac3 dca flac pcm_s16le wmv2 wmav2 \
         mpeg2video mpeg4 mjpeg srt ass webvtt mov_text dvdsub dvbsub; do
  need_encoder "$e"
done
FILTERS="$("$FFMPEG" -hide_banner -filters 2>/dev/null)"
grep -q ' drawtext ' <<<"$FILTERS" || die "this FFmpeg has no drawtext filter"
"$FFMPEG" -hide_banner -bsfs 2>/dev/null | grep -qx dovi_rpu \
  || die "this FFmpeg has no dovi_rpu bitstream filter (files 34 to 36 need it)"

if [[ -z "$FONT" ]]; then
  if command -v fc-match >/dev/null; then FONT="$(fc-match -f '%{file}' 'sans' 2>/dev/null || true)"; fi
  if [[ -z "$FONT" || ! -f "$FONT" ]]; then
    FONT="$(find /usr/share/fonts /usr/local/share/fonts ~/.fonts -type f \( -iname '*.ttf' -o -iname '*.otf' \) 2>/dev/null | head -n1 || true)"
  fi
fi
[[ -n "$FONT" && -f "$FONT" ]] || die "no font found — pass one with --font FILE.ttf"
FONT_EXT="${FONT##*.}"; FONT_EXT="${FONT_EXT,,}"
# The family name the ASS styles ask for. libass matches by family name, so
# a wrong guess only costs the styling, never a path.
FONT_FAMILY="$(fc-scan --format '%{family[0]}' "$FONT" 2>/dev/null || true)"
[[ -n "$FONT_FAMILY" ]] || FONT_FAMILY="$(basename "${FONT%.*}")"

if [[ -e "$OUT" ]]; then
  (( FORCE )) || die "$OUT already exists (use --force to replace it)"
  rm -rf -- "$OUT"
fi
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
A="$OUT/.assets"       # build inputs; deleted at the end
mkdir -p "$A"

log "FFmpeg:  $("$FFMPEG" -version | head -n1)"
FF_MAJOR="$("$FFMPEG" -version | head -n1 | sed -nE 's/^ffmpeg version n?([0-9]+)\..*/\1/p')"
if [[ -n "$FF_MAJOR" && "$FF_MAJOR" -lt 8 ]]; then
  warn "FFmpeg $FF_MAJOR.x: the files will build, but Remuxarr ships 8.1 and reads some of them differently"
  warn "(before 8.1 ffprobe does not report an MP4 track's title, so file 17's 'Forced' title is invisible)."
fi
log "Font:    $FONT ($FONT_FAMILY)"
log "Output:  $OUT"

# ── Building blocks ──────────────────────────────────────────────────────────
FF=("$FFMPEG" -hide_banner -nostdin -loglevel error -y)

# A labelled test-card video input. $1 = label shown on screen.
video_in() {
  local label="$1" size="${2:-320x180}"
  printf -- '-f\nlavfi\n-i\ntestsrc2=s=%s:r=24:d=%s,drawtext=fontfile=%s:text=%s:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.65:boxborderw=4:x=6:y=6\n' \
    "$size" "$DUR" "${FONT//:/\\:}" "'${label}'"
}
# A tone input. Each language gets its own pitch so tracks can be told apart
# by ear: eng 440, ger 550, spa 660, fre 330, ita 770, jpn 880, und 220,
# dan 990, commentary 300.
tone_in() { printf -- '-f\nlavfi\n-i\nsine=f=%s:d=%s,aformat=channel_layouts=stereo\n' "$1" "$DUR"; }

# Collect the lines of a helper's output into an array.
add() { local -n _arr=$1; shift; while IFS= read -r l; do _arr+=("$l"); done < <("$@"); }

srt() {   # srt FILE "TEXT"
  local t="$2"
  printf '1\n00:00:00,500 --> 00:00:01,800\n%s (1/3)\n\n2\n00:00:02,000 --> 00:00:03,300\n%s (2/3)\n\n3\n00:00:03,500 --> 00:00:04,000\n%s (3/3)\n\n' \
    "$t" "$t" "$t" > "$1"
}
vtt() {   # vtt FILE "TEXT"
  printf 'WEBVTT\n\n00:00:00.500 --> 00:00:01.800\n%s (1/3)\n\n00:00:02.000 --> 00:00:03.300\n%s (2/3)\n\n00:00:03.500 --> 00:00:04.000\n%s (3/3)\n\n' \
    "$2" "$2" "$2" > "$1"
}
ass() {   # ass FILE "TEXT" signs(0|1)
  local pos=""; [[ "$3" == 1 ]] && pos='{\pos(160,40)\c&H00FFFF&}'
  cat > "$1" <<EOF
[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,${FONT_FAMILY},16,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.50,0:00:01.80,Default,,0,0,0,,${pos}$2 (1/3)
Dialogue: 0,0:00:02.00,0:00:03.30,Default,,0,0,0,,${pos}$2 (2/3)
Dialogue: 0,0:00:03.50,0:00:04.00,Default,,0,0,0,,${pos}$2 (3/3)
EOF
}

# ── Shared assets ────────────────────────────────────────────────────────────
log "Preparing subtitle, chapter and image assets"
srt "$A/eng.srt"        "ENG"
srt "$A/eng2.srt"       "ENG second plain track"
srt "$A/eng_forced.srt" "ENG FORCED (disposition)"
srt "$A/eng_sdh.srt"    "ENG SDH"
srt "$A/eng_cc.srt"     "ENG CC (title)"
srt "$A/eng_dub.srt"    "ENG DUBTITLE (disposition)"
srt "$A/eng_fdub.srt"   "ENG FORCED+DUB"
srt "$A/fre_forced.srt" "FRE FORCED (title only)"
srt "$A/fre.srt"        "FRE"
srt "$A/spa.srt"        "SPA"
srt "$A/jpn_dub.srt"    "JPN Dubtitle (title)"
srt "$A/und1.srt"       "UND first"
srt "$A/und2.srt"       "UND second"
vtt "$A/eng.vtt"        "ENG WebVTT"
vtt "$A/spa.vtt"        "SPA WebVTT"
vtt "$A/ger.vtt"        "GER WebVTT"
ass "$A/eng_signs.ass"  "ENG Signs and Songs" 1
ass "$A/eng_full.ass"   "ENG Full Subtitles"  0
ass "$A/ger_full.ass"   "GER Volle Untertitel" 0
ass "$A/eng_plain.ass"  "ENG ASS without fonts" 0
# Windows-1252 bytes FFmpeg cannot decode as UTF-8: é è à ç ï
printf '1\r\n00:00:00,500 --> 00:00:01,800\r\nCaf\xe9 cr\xe8me (latin-1, 1/2)\r\n\r\n2\r\n00:00:02,000 --> 00:00:03,300\r\nNa\xefve d\xe9j\xe0 vu (latin-1, 2/2)\r\n\r\n' > "$A/latin1.srt"
printf 'Release notes: this is a non-font attachment.\n' > "$A/release-notes.txt"
# Closed captions in the form they are exchanged in: "Hello" from 1 s to 3.
printf 'Scenarist_SCC V1.0\n\n00:00:01:00\t9420 9420 94ae 94ae 9470 9470 c8e5 ecec ef80 942f 942f\n\n00:00:03:00\t942c 942c\n' > "$A/captions.scc"
printf ';FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=%d\ntitle=Opening\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=%d\nEND=%d\ntitle=Main\n' \
  $((DUR*500)) $((DUR*500)) $((DUR*1000)) > "$A/chapters.txt"
"${FF[@]}" -f lavfi -i "color=c=0x8B0000:s=300x300:d=1,drawtext=fontfile=${FONT//:/\\:}:text='COVER':fontsize=48:fontcolor=white:x=(w-tw)/2:y=(h-th)/2" -frames:v 1 "$A/cover.jpg"

# Bitmap subtitles: PGS from make_pgs.py (or --pgs), VobSub and DVB decoded
# from it and re-encoded by FFmpeg (or --vobsub for a real one).
if [[ -n "$PGS_IN" ]]; then cp -- "$PGS_IN" "$A/pgs.sup"; else "$PYTHON" "$SCRIPT_DIR/make_pgs.py" "$A/pgs.sup" 320 180 3; fi
"${FF[@]}" -fix_sub_duration -i "$A/pgs.sup" -c:s dvbsub -f matroska "$A/dvb.mks"
if [[ -n "$VOBSUB_IN" ]]; then
  "${FF[@]}" -i "$VOBSUB_IN" -map 0:s:0 -c:s copy -f matroska "$A/dvd.mks"
else
  "${FF[@]}" -fix_sub_duration -i "$A/pgs.sup" -c:s dvdsub -f matroska "$A/dvd.mks"
fi

# Common encoder settings
H264=(-c:v libx264 -preset ultrafast -crf 32 -pix_fmt yuv420p -g 48)
HEVC10=(-c:v libx265 -preset ultrafast -crf 32 -pix_fmt yuv420p10le -g 48 -x265-params log-level=error)
# A Dolby Vision configuration record without RPUs. FFmpeg's dovi_rpu filter
# writes one from the stream's colour properties when the input has none
# (ff_dovi_configure_from_codedpar, libavcodec/dovi_rpuenc.c, n8.1.3): none
# at all is Profile 5's IPTPQc2 guess, BT.2020 with PQ is Profile 8.1. The
# packets stay plain HEVC, so these files say nothing about how a player
# shows them, only whether the record survives (explore.py, check 27).
# compression=none: the default, limited, is refused for Profile 5.
DV5=(-vf setparams=color_primaries=unknown:color_trc=unknown:colorspace=unknown
     -bsf:v dovi_rpu=compression=none)
DV81=(-vf setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc
      -bsf:v dovi_rpu=compression=none)
MKV=(-default_mode passthrough)     # only the default flags set below; none inferred

# ── The files ────────────────────────────────────────────────────────────────
# Each block: inputs, maps, codecs, tags, dispositions, output. Where a
# comment names what Remuxarr does, that is at the app's default settings.

f01() {  # Already compliant MP4: the "nothing to do" baseline. Its audio is AAC 5.1, for trying AC3 Forge by hand.
  local a=(); add a video_in "01 clean faststart mp4"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -c:a aac -ac 6 \
    -metadata:s:a:0 language=eng -disposition:a:0 default -movflags +faststart \
    "$OUT/01 - clean faststart.mp4"
}
f02() {  # MP4 with the moov atom at the end -> add fast start.
  local a=(); add a video_in "02 mp4 without faststart"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -c:a aac -metadata:s:a:0 language=eng \
    "$OUT/02 - no faststart.mp4"
}
f03() {  # Typical WEB-DL MKV: combined pass (drop + extract + convert). Non-MP4 DTS is dropped, so MP4 is allowed.
  local a=(); add a video_in "03 webdl typical mkv"
  add a tone_in 440; add a tone_in 550; add a tone_in 300
  a+=(-i "$A/eng.srt" -i "$A/eng_sdh.srt" -i "$A/spa.srt" -i "$A/chapters.txt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map 4 -map 5 -map 6 -map_chapters 7 \
    "${H264[@]}" -strict -2 -c:a:0 eac3 -ac:a:0 6 -c:a:1 dca -ac:a:1 6 -c:a:2 aac -ac:a:2 2 -c:s srt \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -metadata:s:a:2 title="Director's Commentary" \
    -metadata:s:s:0 language=eng -metadata:s:s:1 language=eng -metadata:s:s:1 title="English SDH" \
    -metadata:s:s:2 language=spa \
    -disposition:a:0 default -disposition:a:1 0 -disposition:a:2 0 \
    -disposition:s:0 0 -disposition:s:1 hearing_impaired -disposition:s:2 0 "${MKV[@]}" \
    "$OUT/03 - webdl typical.mkv"
}
f04() {  # External-SRT naming: forced, sdh, dubtitle, numbering, flags given only by title, ASS without fonts.
  local a=(); add a video_in "04 subtitle naming mkv"; add a tone_in 440
  local subs=(eng eng2 eng_forced eng_sdh eng_cc eng_dub eng_fdub fre_forced spa jpn_dub)
  for s in "${subs[@]}"; do a+=(-i "$A/$s.srt"); done
  a+=(-i "$A/eng_plain.ass")
  local maps=(-map 0 -map 1); for i in $(seq 2 12); do maps+=(-map "$i"); done
  "${FF[@]}" "${a[@]}" "${maps[@]}" "${H264[@]}" -c:a aac -c:s srt -c:s:10 ass \
    -metadata:s:a:0 language=eng \
    -metadata:s:s:0 language=eng -metadata:s:s:1 language=eng \
    -metadata:s:s:2 language=eng \
    -metadata:s:s:3 language=eng -metadata:s:s:3 title="English (SDH)" \
    -metadata:s:s:4 language=eng -metadata:s:s:4 title="English [CC]" \
    -metadata:s:s:5 language=eng \
    -metadata:s:s:6 language=eng \
    -metadata:s:s:7 language=fre -metadata:s:s:7 title="Forced" \
    -metadata:s:s:8 language=spa \
    -metadata:s:s:9 language=jpn -metadata:s:s:9 title="Dubtitle" \
    -metadata:s:s:10 language=eng -metadata:s:s:10 title="Styled, no fonts" \
    -disposition:a:0 default \
    -disposition:s:0 0 -disposition:s:1 0 -disposition:s:2 forced -disposition:s:3 0 -disposition:s:4 0 \
    -disposition:s:5 dub -disposition:s:6 forced+dub -disposition:s:7 0 -disposition:s:8 0 \
    -disposition:s:9 0 -disposition:s:10 0 "${MKV[@]}" \
    "$OUT/04 - subtitle naming.mkv"
}
f05() {  # DVD rip: MPEG-2 + VobSub. Image-subtitle review with two kept tracks (one kept only because forced).
  local a=(); add a video_in "05 dvd vobsub mkv" 320x180; add a tone_in 440
  a+=(-i "$A/dvd.mks" -i "$A/dvd.mks" -i "$A/dvd.mks")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2:s:0 -map 3:s:0 -map 4:s:0 \
    -c:v mpeg2video -q:v 6 -c:a ac3 -c:s copy \
    -metadata:s:a:0 language=eng -metadata:s:s:0 language=eng -metadata:s:s:1 language=fre \
    -metadata:s:s:2 language=spa -disposition:a:0 default \
    -disposition:s:0 0 -disposition:s:1 forced -disposition:s:2 0 "${MKV[@]}" \
    "$OUT/05 - dvd vobsub.mkv"
}
f06() {  # Anime BD: HEVC 10-bit, PGS + styled ASS + fonts -> one review giving both reasons (image subtitle, fonts).
  local a=(); add a video_in "06 anime bd mkv"; add a tone_in 880; add a tone_in 440
  a+=(-i "$A/pgs.sup" -i "$A/eng_signs.ass" -i "$A/eng_full.ass" -i "$A/ger_full.ass")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map 4 -map 5 -map 6 \
    -c:v libx265 -preset ultrafast -pix_fmt yuv420p10le -x265-params log-level=error \
    -c:a:0 flac -c:a:1 aac -c:s:0 copy -c:s:1 ass -c:s:2 ass -c:s:3 ass \
    -metadata:s:a:0 language=jpn -metadata:s:a:1 language=eng \
    -metadata:s:s:0 language=eng -metadata:s:s:0 title="PGS (Blu-ray)" \
    -metadata:s:s:1 language=eng -metadata:s:s:1 title="Signs & Songs" \
    -metadata:s:s:2 language=eng -metadata:s:s:2 title="Full Subtitles" \
    -metadata:s:s:3 language=ger -metadata:s:s:3 title="Deutsch" \
    -disposition:a:0 default -disposition:a:1 0 \
    -disposition:s:0 0 -disposition:s:1 forced -disposition:s:2 default -disposition:s:3 0 \
    -attach "$FONT" -metadata:s:t:0 mimetype="font/$FONT_EXT" -metadata:s:t:0 filename="Modern.$FONT_EXT" \
    -attach "$FONT" -metadata:s:t:1 mimetype=application/x-truetype-font -metadata:s:t:1 filename="Legacy.$FONT_EXT" \
    "${MKV[@]}" "$OUT/06 - anime bd pgs and fonts.mkv"
}
f07() {  # Fonts that serve nothing kept: filename-only font + non-font attachment, styled track not in keep list.
  local a=(); add a video_in "07 fonts unused mkv"; add a tone_in 440
  a+=(-i "$A/eng.srt" -i "$A/ger_full.ass")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 "${H264[@]}" -c:a aac -c:s:0 srt -c:s:1 ass \
    -metadata:s:a:0 language=eng -metadata:s:s:0 language=eng -metadata:s:s:1 language=ger \
    -disposition:a:0 default -disposition:s:0 0 -disposition:s:1 0 \
    -attach "$FONT" -metadata:s:t:0 mimetype=application/octet-stream -metadata:s:t:0 filename="NoMimetype.$FONT_EXT" \
    -attach "$A/release-notes.txt" -metadata:s:t:1 mimetype=text/plain -metadata:s:t:1 filename=release-notes.txt \
    "${MKV[@]}" "$OUT/07 - fonts unused.mkv"
}
f08() {  # Good + non-UTF-8 subtitle in a file with audio -> combined pass fails -> BOTH tracks flagged (subtitle_encoding).
  local a=(); add a video_in "08 bad utf8 combined"; add a tone_in 440; add a tone_in 550
  a+=(-i "$A/eng.srt" -i "$A/latin1.srt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map 4 "${H264[@]}" -c:a aac -c:s copy \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -metadata:s:s:0 language=eng \
    -metadata:s:s:1 language=eng -metadata:s:s:1 title="SDH (latin-1)" \
    -disposition:a:0 default -disposition:a:1 0 -disposition:s:0 0 -disposition:s:1 hearing_impaired "${MKV[@]}" \
    "$OUT/08 - bad utf8 subtitle with remux.mkv"
}
f09() {  # Same subtitles, NO audio and VP9 video (no MP4, so extraction is the only work) -> the two-pass loop.
  # Every audio track gets a copy or drop action, and any action besides an
  # extraction sends the job down the combined pass, so this file has no
  # audio and nothing else to change.
  local a=(); add a video_in "09 bad utf8 two pass"
  a+=(-i "$A/eng.srt" -i "$A/latin1.srt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 \
    -c:v libvpx-vp9 -deadline realtime -cpu-used 8 -b:v 150k -c:s copy \
    -metadata:s:s:0 language=eng -metadata:s:s:1 language=eng -metadata:s:s:1 title="SDH (latin-1)" \
    -disposition:s:0 0 -disposition:s:1 hearing_impaired "${MKV[@]}" \
    "$OUT/09 - bad utf8 subtitle two pass.mkv"
}
f10() {  # Corrupt AAC packets: copy fails in the muxer -> the job fails, file left alone (remux-only path).
  local a=(); add a video_in "10 corrupt audio remux"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -movflags +faststart \
    "$A/clean10.mp4"
  "$PYTHON" "$SCRIPT_DIR/corrupt_aac.py" "$A/clean10.mp4" "$OUT/10 - corrupt audio remux.mp4" a:0 60 >/dev/null
}
f11() {  # Corrupt AAC + a mov_text subtitle to extract -> the same failure on the combined path.
  local a=(); add a video_in "11 corrupt audio combined"; add a tone_in 440; add a tone_in 550
  a+=(-i "$A/eng.srt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 "${H264[@]}" -c:a aac -c:s mov_text \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -metadata:s:s:0 language=eng \
    -movflags +faststart "$A/clean11.mp4"
  "$PYTHON" "$SCRIPT_DIR/corrupt_aac.py" "$A/clean11.mp4" "$OUT/11 - corrupt audio combined.mp4" a:0 60 >/dev/null
}
f12() {  # One untagged AAC 5.1 track + two untagged subtitles (tagged und and undefined).
  local a=(); add a video_in "12 und single audio"; add a tone_in 220
  a+=(-i "$A/und1.srt" -i "$A/und2.srt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 "${H264[@]}" -c:a aac -ac 6 -c:s srt \
    -metadata:s:a:0 language=und -metadata:s:s:0 language=und -metadata:s:s:1 language=undefined \
    -disposition:a:0 default -disposition:s:0 0 -disposition:s:1 0 "${MKV[@]}" \
    "$OUT/12 - und single audio.mkv"
}
f13() {  # Two untagged audio tracks + one und and one eng subtitle.
  local a=(); add a video_in "13 und multi audio"; add a tone_in 220; add a tone_in 260
  a+=(-i "$A/und1.srt" -i "$A/eng.srt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map 4 "${H264[@]}" \
    -c:a:0 aac -c:a:1 ac3 -ac:a:1 6 -c:s srt \
    -metadata:s:a:0 language=und -metadata:s:a:1 language=und \
    -metadata:s:s:0 language=und -metadata:s:s:1 language=eng \
    -disposition:a:0 default -disposition:a:1 0 -disposition:s:0 0 -disposition:s:1 0 "${MKV[@]}" \
    "$OUT/13 - und multi audio.mkv"
}
f14() {  # No preferred-language audio (the default-flag safety net), kept WebVTT holds MKV, MKV cover art.
  local a=(); add a video_in "14 no preferred audio"; add a tone_in 770; add a tone_in 660
  a+=(-i "$A/eng.vtt" -i "$A/spa.vtt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map 4 "${H264[@]}" \
    -c:a:0 eac3 -c:a:1 aac -c:s webvtt \
    -metadata:s:a:0 language=ita -metadata:s:a:1 language=spa \
    -metadata:s:s:0 language=eng -metadata:s:s:1 language=spa \
    -disposition:a:0 default -disposition:a:1 0 -disposition:s:0 0 -disposition:s:1 0 \
    -attach "$A/cover.jpg" -metadata:s:t:0 mimetype=image/jpeg -metadata:s:t:0 filename=cover.jpg \
    "${MKV[@]}" "$OUT/14 - no preferred audio.mkv"
}
f15() {  # Two-letter and ISO 639-2/T tags: en / deu / fra.
  local a=(); add a video_in "15 two letter tags"; add a tone_in 440; add a tone_in 550
  a+=(-i "$A/eng.srt" -i "$A/fre.srt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map 4 "${H264[@]}" -c:a aac -c:s srt \
    -metadata:s:a:0 language=en -metadata:s:a:1 language=deu \
    -metadata:s:s:0 language=en -metadata:s:s:1 language=fra \
    -disposition:a:0 default -disposition:a:1 0 -disposition:s:0 0 -disposition:s:1 0 "${MKV[@]}" \
    "$OUT/15 - two letter tags.mkv"
}
f16() {  # Camera-style QuickTime .mov: PCM audio, moov at the end behind a 64-bit mdat header (as any >4 GB file has). Left as it is under every profile, as every QuickTime movie is (probe.recording_signs).
  local a=(); add a video_in "16 camera quicktime mov"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -c:a pcm_s16le -metadata:s:a:0 language=eng -f mov \
    "$OUT/16 - camera quicktime.mov"
  # FFmpeg writes an 8-byte 'wide' placeholder right before 'mdat' for exactly
  # this upgrade. Rewriting those 16 bytes as size=1 + 'mdat' + 64-bit size
  # changes no sample offset, so the file plays exactly as before.
  "$PYTHON" - "$OUT/16 - camera quicktime.mov" <<'PY'
import struct, sys
p = sys.argv[1]; d = bytearray(open(p, "rb").read()); i = 0
while i < len(d):
    size, kind = struct.unpack(">I4s", d[i:i + 8])
    if kind == b"wide" and size == 8 and d[i + 12:i + 16] == b"mdat":
        mdat = struct.unpack(">I", d[i + 8:i + 12])[0]
        d[i:i + 16] = struct.pack(">I4sQ", 1, b"mdat", mdat + 8)
        open(p, "wb").write(d); sys.exit(0)
    i += size
sys.exit("no wide+mdat pair found")
PY
}
f17() {  # iTunes-style .m4v: cover art, chapters, mov_text forced by title only, a language to drop.
  local a=(); add a video_in "17 itunes m4v"; add a tone_in 440; add a tone_in 550
  a+=(-i "$A/eng_forced.srt" -i "$A/cover.jpg" -i "$A/chapters.txt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map 4 -map_chapters 5 \
    "${H264[@]}" -c:v:1 copy -disposition:v:1 attached_pic -c:a aac -c:s mov_text \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -metadata:s:s:0 language=eng -metadata:s:s:0 title="English (Forced)" \
    -movflags +faststart -f mp4 "$OUT/17 - itunes.m4v"
}
f18() {  # Old Xvid AVI: MPEG-4 ASP with B-frames, unpacked as FFmpeg's encoder writes them, + MP3, no language tags -> converts to MP4.
  local a=(); add a video_in "18 xvid avi"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -c:v mpeg4 -vtag XVID -bf 2 -q:v 5 -c:a libmp3lame -b:a 96k \
    "$OUT/18 - xvid.avi"
}
f19() {  # DVB broadcast recording: audio description track + DVB bitmap subtitles -> image review.
  local a=(); add a video_in "19 dvb recording ts"; add a tone_in 440; add a tone_in 445
  a+=(-i "$A/dvb.mks")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3:s:0 "${H264[@]}" -c:a aac -c:s copy \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=eng -metadata:s:s:0 language=eng \
    -disposition:a:1 visual_impaired -f mpegts "$OUT/19 - dvb recording.ts"
}
f20() {  # Blu-ray .m2ts: AC3 5.1 in two languages -> drop one, convert to .mp4.
  local a=(); add a video_in "20 bluray m2ts"; add a tone_in 440; add a tone_in 330
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a ac3 -ac 6 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=fre \
    -f mpegts -mpegts_m2ts_mode 1 "$OUT/20 - bluray.m2ts"
}
f21() {  # Windows Media: wmv2 + wmav2 cannot go to MP4 -> remuxed as ASF, keeps .wmv.
  local a=(); add a video_in "21 windows media wmv"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -c:v wmv2 -b:v 300k -c:a wmav2 -b:a 64k \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -f asf "$OUT/21 - windows media.wmv"
}
f22() {  # Flash video: H.264 + AAC with no language -> converts to MP4. With MP4 off its job is refused: no muxer entry for flv.
  local a=(); add a video_in "22 flash flv"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -c:a aac -f flv "$OUT/22 - flash.flv"
}
f23() {  # YouTube-style WebM: VP9 + Opus + WebVTT. Reads as mkv, keeps .webm.
  local a=(); add a video_in "23 youtube webm"; add a tone_in 440
  a+=(-i "$A/eng.vtt" -i "$A/ger.vtt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 \
    -c:v libvpx-vp9 -deadline realtime -cpu-used 8 -b:v 150k -c:a libopus -b:a 48k -c:s webvtt \
    -metadata:s:a:0 language=eng -metadata:s:s:0 language=eng -metadata:s:s:1 language=ger \
    -f webm "$OUT/23 - youtube.webm"
}
f24() {  # Matroska bytes behind an .mp4 name: converts to MP4 at the SAME path.
  local a=(); add a video_in "24 mkv named mp4"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 "${MKV[@]}" -f matroska "$OUT/24 - matroska named mp4.mp4"
}
f25() {  # No video stream at all: two FLAC tracks, one to drop.
  local a=(); add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -c:a flac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 "${MKV[@]}" "$OUT/25 - audio only.mkv"
}

f26() {  # A zero-byte .mkv (an interrupted copy): ffprobe fails, the scan records an error.
  : > "$OUT/26 - unreadable empty file.mkv"
}
f27() {  # AC3 Forge on an MKV: AAC 5.1 beside a stereo commentary, a font, cover art and chapters.
  local a=(); add a video_in "27 forge mkv"; add a tone_in 440; add a tone_in 300
  a+=(-i "$A/eng.srt" -i "$A/chapters.txt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map_chapters 4 "${H264[@]}" \
    -c:a aac -ac:a:0 6 -ac:a:1 2 -c:s srt \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=eng -metadata:s:a:1 title=Commentary \
    -metadata:s:s:0 language=eng \
    -disposition:a:0 default -disposition:a:1 comment -disposition:s:0 0 \
    -attach "$FONT" -metadata:s:t:0 mimetype=application/x-truetype-font -metadata:s:t:0 filename="Forge.$FONT_EXT" \
    -attach "$A/cover.jpg" -metadata:s:t:1 mimetype=image/jpeg -metadata:s:t:1 filename=cover.jpg \
    "${MKV[@]}" "$OUT/27 - forge mkv.mkv"
}
f28() {  # AC3 Forge on an MP4: AAC 5.1 with a title, a second language, mov_text, cover art and chapters.
  local a=(); add a video_in "28 forge mp4"; add a tone_in 440; add a tone_in 330
  a+=(-i "$A/eng.srt" -i "$A/cover.jpg" -i "$A/chapters.txt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 -map 4 -map_chapters 5 \
    "${H264[@]}" -c:v:1 copy -disposition:v:1 attached_pic -c:a aac -ac:a:0 6 -ac:a:1 2 -c:s mov_text \
    -metadata:s:a:0 language=eng -metadata:s:a:0 title=Surround -metadata:s:a:1 language=fre \
    -metadata:s:s:0 language=eng -disposition:a:0 default -disposition:a:1 0 -disposition:s:0 0 \
    -movflags +faststart -f mp4 "$OUT/28 - forge mp4.mp4"
}
f29() {  # Xvid AVI from libxvid: B-frames packed, signed DivX503b1393p -> stays AVI, as MP4 cannot take packed frames correctly.
  local a=(); add a video_in "29 packed xvid avi"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -c:v libxvid -bf 2 -q:v 5 -c:a libmp3lame -b:a 96k \
    "$OUT/29 - packed xvid.avi"
}
f30() {  # QuickTime .mov with chapters: titled AAC 5.1 (an AC3 Forge candidate), PCM ("sowt") in fra to drop. Left as it is too: no job, no revert point, and AC3 Forge does not offer it.
  # fra, not fre: the QuickTime muxer writes only languages in the Macintosh table, which has fra (PARKED 42).
  local a=(); add a video_in "30 quicktime two languages"; add a tone_in 440; add a tone_in 550
  a+=(-i "$A/chapters.txt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map_chapters 3 "${H264[@]}" \
    -c:a:0 aac -ac:a:0 6 -c:a:1 pcm_s16le -metadata:s:v:0 language=eng \
    -metadata:s:a:0 language=eng -metadata:s:a:0 title=Surround -metadata:s:a:1 language=fra \
    -disposition:a:0 default -disposition:a:1 0 -f mov "$OUT/30 - quicktime two languages.mov"
}
f31() {  # QuickTime .mov, fast start already, all English: nothing to do where English is kept. Left as it is too, and AC3 Forge does not offer it.
  local a=(); add a video_in "31 quicktime forge"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" \
    -c:a:0 aac -ac:a:0 6 -c:a:1 pcm_s16le -metadata:s:v:0 language=eng \
    -metadata:s:a:0 language=eng -metadata:s:a:0 title=Surround -metadata:s:a:1 language=eng \
    -disposition:a:0 default -disposition:a:1 0 -movflags +faststart -f mov "$OUT/31 - quicktime forge.mov"
}
f32() {  # Matroska dated to the microsecond, as mkvmerge writes its date (issue #61): the date survives a job (to the second in MP4, which holds whole seconds), a Forge run and a revert. AAC 5.1 for AC3 Forge, German to drop.
  local a=(); add a video_in "32 dated mkv"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 \
    -metadata creation_time=2026-11-20T08:00:15.460353Z "${MKV[@]}" "$OUT/32 - dated mkv.mkv"
}
f33() {  # MP4 with the date a download carries, in whole seconds as MP4 holds it: kept by a job and a revert. German to drop.
  local a=(); add a video_in "33 dated mp4"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 \
    -metadata creation_time=2014-03-02T10:20:30.000000Z -movflags +faststart "$OUT/33 - dated mp4.mp4"
}
f34() {  # Dolby Vision Profile 5 in Matroska (issue #62): no HDR10 or SDR layer under it, so a player not told it is Dolby Vision shows it in the wrong colours. With Convert Dolby Vision Files to MP4 on, its record survives a conversion to MP4, a Forge run on that MP4 and a revert (check 27); with it off, the file stays Matroska (check 28). AAC 5.1 for AC3 Forge, German to drop.
  local a=(); add a video_in "34 dolby vision p5 mkv"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${HEVC10[@]}" "${DV5[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 "${MKV[@]}" "$OUT/34 - dolby vision p5 mkv.mkv"
}
f35() {  # Dolby Vision Profile 8.1 in Matroska: an HDR10-compatible layer under it (compatibility 1). With Convert Dolby Vision Files to MP4 on, its record survives a conversion to MP4 and a revert (check 27); with it off, the file stays Matroska (check 28). German to drop.
  local a=(); add a video_in "35 dolby vision p8.1 mkv"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${HEVC10[@]}" "${DV81[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 "${MKV[@]}" "$OUT/35 - dolby vision p8.1 mkv.mkv"
}
f36() {  # Dolby Vision Profile 5 in MP4: sample entry dvh1 and a dvcC box, which FFmpeg's MP4 muxer writes only with -strict unofficial. Its record survives a job that drops a track, a Forge run and a revert (check 27). AAC 5.1 for AC3 Forge, German to drop.
  local a=(); add a video_in "36 dolby vision p5 mp4"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${HEVC10[@]}" "${DV5[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 \
    -tag:v dvh1 -strict unofficial -movflags +faststart -f mp4 "$OUT/36 - dolby vision p5 mp4.mp4"
}

f37() {  # Matroska with an IMDB and a TMDB ID among its own tags, which FFmpeg cannot write into an MP4 (issue #67). Tags an MP4 Can't Hold leaves it as it is, converts it without them, or keeps it Matroska with the German track still dropped; a revert of the conversion gives them back. German to drop.
  local a=(); add a video_in "37 tagged matroska"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 \
    -metadata title="Tagged Film" -metadata IMDB=tt0000037 -metadata TMDB=movie/37 \
    "$OUT/37 - tagged matroska.mkv"
}
f38() {  # MP4 with a tag of its own kept as a QuickTime key, which an MP4 rewrite drops: left as it is whatever Tags an MP4 Can't Hold says, as a revert could not write it back either. German to drop.
  local a=(); add a video_in "38 tagged mp4"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -disposition:a:0 default -disposition:a:1 0 \
    -metadata purchase_date=2020-01-01 -movflags +use_metadata_tags+faststart \
    "$OUT/38 - tagged mp4.mp4"
}

# Files 39 and 40 hold what only mkvmerge writes, so FFmpeg makes their
# streams and mkvmerge puts them together. --no-date: mkvmerge would
# otherwise stamp each build with the time it ran.
f39() {  # Matroska whose languages carry a region (BCP 47): en-GB and en-US subtitles share the old code eng, and es-419 and es-ES share spa, so only the regional tag tells each pair apart, as in a real web release. Checks 31: a kept track keeps its region. German (de-AT) audio and the Spanish subtitles to drop.
  local a=(); add a video_in "39 regional languages"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac "$A/f39.mkv"
  srt "$A/f39_engb.srt" "EN-GB"; srt "$A/f39_enus.srt" "EN-US"; srt "$A/f39_frca.srt" "FR-CA"
  srt "$A/f39_es419.srt" "ES-419"; srt "$A/f39_eses.srt" "ES-ES"
  "$MKVMERGE" -q --no-date -o "$OUT/39 - regional languages.mkv" \
    --language 1:en-GB --language 2:de-AT --default-track-flag 2:0 "$A/f39.mkv" \
    --language 0:en-GB --default-track-flag 0:0 "$A/f39_engb.srt" \
    --language 0:en-US --default-track-flag 0:0 "$A/f39_enus.srt" \
    --language 0:fr-CA --default-track-flag 0:0 "$A/f39_frca.srt" \
    --language 0:es-419 --default-track-flag 0:0 "$A/f39_es419.srt" \
    --language 0:es-ES --default-track-flag 0:0 "$A/f39_eses.srt"
}

f40() {  # Matroska with two chapter editions, a nested chapter, a chapter named in English and in French, and tags at the collection (70) and film (50) levels plus one aimed at a chapter. FFmpeg writes back one edition, no nesting, one name per chapter and no chapter language. Checks 32 and 33. German audio to drop.
  local a=(); add a video_in "40 chapters and tag levels"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac "$A/f40.mkv"
  hms() { printf '%02d:%02d:%02d.000' $(( $1 / 3600 )) $(( $1 % 3600 / 60 )) $(( $1 % 60 )); }
  local mid end; mid="$(hms $(( DUR / 2 )))"; end="$(hms "$DUR")"
  cat > "$A/f40_chapters.xml" <<XML
<?xml version="1.0"?>
<Chapters>
 <EditionEntry><EditionFlagDefault>1</EditionFlagDefault>
  <ChapterAtom><ChapterUID>401</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart><ChapterTimeEnd>${mid}</ChapterTimeEnd>
   <ChapterDisplay><ChapterString>Part one</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay>
   <ChapterDisplay><ChapterString>Partie un</ChapterString><ChapLanguageIETF>fr</ChapLanguageIETF></ChapterDisplay>
   <ChapterAtom><ChapterUID>402</ChapterUID><ChapterTimeStart>00:00:01.000</ChapterTimeStart><ChapterTimeEnd>00:00:02.000</ChapterTimeEnd>
    <ChapterDisplay><ChapterString>Nested</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
  </ChapterAtom>
  <ChapterAtom><ChapterUID>403</ChapterUID><ChapterTimeStart>${mid}</ChapterTimeStart><ChapterTimeEnd>${end}</ChapterTimeEnd>
   <ChapterDisplay><ChapterString>Part two</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
 <EditionEntry>
  <ChapterAtom><ChapterUID>404</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart><ChapterTimeEnd>${end}</ChapterTimeEnd>
   <ChapterDisplay><ChapterString>Director's cut</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
</Chapters>
XML
  cat > "$A/f40_tags.xml" <<'XML'
<?xml version="1.0"?>
<Tags>
 <Tag><Targets><TargetTypeValue>70</TargetTypeValue></Targets><Simple><Name>TITLE</Name><String>The Collection</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue></Targets><Simple><Name>TITLE</Name><String>The Film</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>30</TargetTypeValue><ChapterUID>403</ChapterUID></Targets><Simple><Name>TITLE</Name><String>The Second Part</String></Simple></Tag>
</Tags>
XML
  "$MKVMERGE" -q --no-date -o "$OUT/40 - chapter editions and tag levels.mkv" \
    --chapters "$A/f40_chapters.xml" --global-tags "$A/f40_tags.xml" \
    --language 1:en --language 2:de --default-track-flag 2:0 "$A/f40.mkv"
}

f41() {  # Matroska whose cover art comes before a font. A revert attaches the cover again after the font (ffmpeg.restore_layout): check 11 lists the move, and a cover back as a video track is a finding. French audio to drop, for a revert point.
  local a=(); add a video_in "41 cover before a font"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=fre -disposition:a:1 0 \
    -attach "$A/cover.jpg" -metadata:s:t:0 mimetype=image/jpeg -metadata:s:t:0 filename=cover.jpg \
    -attach "$FONT" -metadata:s:t:1 mimetype=application/x-truetype-font -metadata:s:t:1 filename="Cover.$FONT_EXT" \
    "${MKV[@]}" "$OUT/41 - cover before a font.mkv"
}

f42() {  # Matroska series episode: en-GB main and en-GB commentary audio, Japanese to drop, an en-GB subtitle, show, season, episode, title and release date in tags that name their levels, and chapters named in English and French. Profile r02 converts it to MP4, which holds no region: a rescan must keep both English tracks (check 7). Checks 37 and 38: the MP4's show, season, episode, track number, date and title, and each chapter's name in the language kept.
  local a=(); add a video_in "42 series episode"; add a tone_in 440; add a tone_in 550; add a tone_in 660
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 "${H264[@]}" -c:a aac "$A/f42.mkv"
  srt "$A/f42_engb.srt" "EN-GB"
  local mid; mid="$(printf '%02d:%02d:%02d.000' $(( DUR / 2 / 3600 )) $(( DUR / 2 % 3600 / 60 )) $(( DUR / 2 % 60 )))"
  cat > "$A/f42_tags.xml" <<XML
<?xml version="1.0"?>
<Tags>
 <Tag><Targets><TargetTypeValue>70</TargetTypeValue><TargetType>COLLECTION</TargetType></Targets><Simple><Name>TITLE</Name><String>The Show</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>60</TargetTypeValue><TargetType>SEASON</TargetType></Targets><Simple><Name>PART_NUMBER</Name><String>2</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue><TargetType>EPISODE</TargetType></Targets>
  <Simple><Name>TITLE</Name><String>The Episode</String></Simple>
  <Simple><Name>PART_NUMBER</Name><String>5</String></Simple>
  <Simple><Name>DATE_RELEASED</Name><String>2024-10-24</String></Simple></Tag>
</Tags>
XML
  cat > "$A/f42_chapters.xml" <<XML
<?xml version="1.0"?>
<Chapters><EditionEntry>
 <ChapterAtom><ChapterUID>421</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
  <ChapterDisplay><ChapterString>Part one</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay>
  <ChapterDisplay><ChapterString>Partie un</ChapterString><ChapLanguageIETF>fr</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 <ChapterAtom><ChapterUID>422</ChapterUID><ChapterTimeStart>${mid}</ChapterTimeStart>
  <ChapterDisplay><ChapterString>Part two</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
</EditionEntry></Chapters>
XML
  "$MKVMERGE" -q --no-date -o "$OUT/42 - series episode.mkv" --title "" \
    --global-tags "$A/f42_tags.xml" --chapters "$A/f42_chapters.xml" \
    --language 1:en-GB --track-name 1:Main \
    --language 2:en-GB --track-name 2:Commentary --commentary-flag 2:1 --default-track-flag 2:0 \
    --language 3:ja --default-track-flag 3:0 "$A/f42.mkv" \
    --language 0:en-GB --default-track-flag 0:0 "$A/f42_engb.srt"
}

f43() {  # Matroska that converts to MP4 with nothing dropped: one en-GB AAC track, file 40's two chapter editions, nested chapter, chapter named in two languages and tags at three levels, and a title, the one its tags give: another would keep it from becoming an MP4. The MP4 holds every track and none of the rest, so the job removes no track and still gets a revert point, one that stores no tracks (revert_capture.restorable_changes). Check 9, and the revert gives every one of them back.
  local a=(); add a video_in "43 converts dropping nothing"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -c:a aac "$A/f43.mkv"
  "$MKVMERGE" -q --no-date -o "$OUT/43 - converts dropping nothing.mkv" --title "The Film" \
    --chapters "$A/f40_chapters.xml" --global-tags "$A/f40_tags.xml" \
    --language 1:en-GB "$A/f43.mkv"
}

f44() {  # Matroska with a font and no subtitle, which converts to MP4: the MP4 cannot hold the font, and the job removes no track, so the font alone is stored, behind a placeholder track (ffmpeg.sidecar_placeholder). Check 9, and the revert gives the font back as it was (check 11).
  local a=(); add a video_in "44 fonts only"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -c:a aac -metadata:s:a:0 language=eng \
    -attach "$FONT" -metadata:s:t:0 mimetype=application/x-truetype-font -metadata:s:t:0 filename="Only.$FONT_EXT" \
    "${MKV[@]}" "$OUT/44 - fonts only.mkv"
}
f45() {  # Flash video with onTextData captions, which FFmpeg reads as a "text" subtitle with no language: kept whatever the settings, and an MP4 cannot take it, so the file stays FLV. It used to be planned as an MP4, and the job failed at FFmpeg's header write.
  local a=(); add a video_in "45 flash captions"; add a tone_in 440
  a+=(-i "$A/eng.srt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -c:s text -f flv "$OUT/45 - flash with captions.flv"
}

f46() {  # AC3 Forge on an MP4 with its own tags, all of which FFmpeg's MP4 muxer writes back: a title, a show, a season and an episode, a comment and a description, with a titled English AAC 5.1 beside a French track. Forge must keep every one through the add and the undo (checks 26 and 30). A Keep Audio without English drops the AAC 5.1, and with it the candidate.
  local a=(); add a video_in "46 forge tagged mp4"; add a tone_in 440; add a tone_in 330
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 \
    -metadata:s:a:0 language=eng -metadata:s:a:0 title="Main mix" -metadata:s:a:1 language=fre \
    -disposition:a:0 default -disposition:a:1 0 \
    -metadata title="A Forged Episode" -metadata show="A Show" -metadata season_number=2 \
    -metadata episode_sort=5 -metadata comment="A comment" -metadata description="A description" \
    -movflags +faststart -f mp4 "$OUT/46 - forge tagged mp4.mp4"
}

f47() {  # AC3 Forge on a Matroska holding what only mkvmerge keeps: an en-GB AAC 5.1 with a comment aimed at it, a de-AT stereo track to drop, an en-GB subtitle, two chapter editions, a nested chapter, a chapter named in English and French, the collection's title at level 70, and the film's title and an IMDB ID at 50, which Tags an MP4 Can't Hold keeps out of MP4 unless set to drop_tags, so Forge meets it as Matroska in most profiles. Forge writes with FFmpeg and puts all of this back (mkvtoolnix.put_back_after_forge): checks 26, 30 and 31 to 33 after the add and the undo.
  local a=(); add a video_in "47 forge matroska kept whole"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 "$A/f47.mkv"
  srt "$A/f47_engb.srt" "EN-GB"
  local mid; mid="$(printf '%02d:%02d:%02d.000' $(( DUR / 2 / 3600 )) $(( DUR / 2 % 3600 / 60 )) $(( DUR / 2 % 60 )))"
  cat > "$A/f47_chapters.xml" <<XML
<?xml version="1.0"?>
<Chapters>
 <EditionEntry><EditionFlagDefault>1</EditionFlagDefault>
  <ChapterAtom><ChapterUID>471</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Part one</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay>
   <ChapterDisplay><ChapterString>Partie un</ChapterString><ChapLanguageIETF>fr</ChapLanguageIETF></ChapterDisplay>
   <ChapterAtom><ChapterUID>472</ChapterUID><ChapterTimeStart>00:00:01.000</ChapterTimeStart>
    <ChapterDisplay><ChapterString>Nested</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
  </ChapterAtom>
  <ChapterAtom><ChapterUID>473</ChapterUID><ChapterTimeStart>${mid}</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Part two</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
 <EditionEntry>
  <ChapterAtom><ChapterUID>474</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Director's cut</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
</Chapters>
XML
  cat > "$A/f47_tags.xml" <<XML
<?xml version="1.0"?>
<Tags>
 <Tag><Targets><TargetTypeValue>70</TargetTypeValue></Targets><Simple><Name>TITLE</Name><String>The Collection</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue></Targets>
  <Simple><Name>TITLE</Name><String>The Forged Film</String></Simple>
  <Simple><Name>IMDB</Name><String>tt0000047</String></Simple></Tag>
</Tags>
XML
  cat > "$A/f47_track.xml" <<XML
<?xml version="1.0"?>
<Tags><Tag><Targets><TargetTypeValue>50</TargetTypeValue></Targets>
 <Simple><Name>COMMENT</Name><String>Main mix</String></Simple></Tag></Tags>
XML
  "$MKVMERGE" -q --no-date -o "$OUT/47 - forge matroska kept whole.mkv" \
    --chapters "$A/f47_chapters.xml" --global-tags "$A/f47_tags.xml" \
    --language 1:en-GB --tags 1:"$A/f47_track.xml" \
    --language 2:de-AT --default-track-flag 2:0 "$A/f47.mkv" \
    --language 0:en-GB --default-track-flag 0:0 "$A/f47_engb.srt"
}

f48() {  # File 42 with file 27's English AAC 5.1 added by mkvmerge, so AC3 Forge lists it. Where a job relabels the English Main track Japanese and drops the Japanese one (a language question answered Japanese, as in p05 and p15), the kept track looks exactly like the dropped one in every field revert matching compares. Forge's revert capture used to match the two, store Main again and lose the Japanese track (check 11 after the revert); it now follows each track around the AC3 as a job's capture does.
  "$MKVMERGE" -q --no-date -o "$OUT/48 - forge after a relabel.mkv" "$OUT/42 - series episode.mkv" \
    -D -S -B -M --no-chapters --no-global-tags -a 1 --language 1:en "$OUT/27 - forge mkv.mkv"
}
f49() {  # MP4 whose chapters are only a Nero chpl atom, with no QuickTime chapter track: FFmpeg writes both forms, so make_chpl.py puts FFmpeg's own chpl atom into the file written without chapters. An English AAC 5.1 (so AC3 Forge lists it) beside German stereo to drop. A job, a Forge run and a revert, all written by FFmpeg, add the chapter track; check 11 accepts that one track after a revert, as the root README's Limitations say.
  local a=(); add a video_in "49 nero chapters only"; add a tone_in 440; add a tone_in 550
  a+=(-i "$A/chapters.txt")
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map_chapters 3 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -disposition:a:0 default -disposition:a:1 0 \
    -f mp4 "$A/f49_chapters.mp4"
  "${FF[@]}" -i "$A/f49_chapters.mp4" -map 0:v -map 0:a -map_chapters -1 -c copy -f mp4 "$A/f49_none.mp4"
  "$PYTHON" "$SCRIPT_DIR/make_chpl.py" "$A/f49_chapters.mp4" "$A/f49_none.mp4" "$OUT/49 - nero chapters only.mp4"
}
f50() {  # Matroska whose cover is a video track, before the film: a JPEG mapped in as FFmpeg maps any image, with no attached_pic. With Remove Cover Art on a job drops it and a revert gives it back; with it off it stays, also in an MP4. French audio to drop, for a job either way.
  local a=(); add a video_in "50 cover as a video track"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=fre -disposition:a:1 0 "${MKV[@]}" "$A/f50_film.mkv"
  "${FF[@]}" -i "$A/cover.jpg" -i "$A/f50_film.mkv" -map 0 -map 1 -c copy "${MKV[@]}" "$OUT/50 - cover as a video track.mkv"
}
f51() {  # Matroska holding two cuts of a film as ordered chapters (EditionFlagOrdered): the first and default edition skips the middle, the second plays it all. An MP4 plays straight through whatever its chapters say, so Prefer MP4 Container leaves it Matroska. An English AAC 5.1, so AC3 Forge lists it, and a German stereo track to drop.
  local a=(); add a video_in "51 ordered chapters"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 "$A/f51.mkv"
  local third two end; third="$(hms $(( DUR / 3 )))"; two="$(hms $(( DUR * 2 / 3 )))"; end="$(hms "$DUR")"
  cat > "$A/f51_chapters.xml" <<XML
<?xml version="1.0"?>
<Chapters>
 <EditionEntry><EditionFlagDefault>1</EditionFlagDefault><EditionFlagOrdered>1</EditionFlagOrdered>
  <ChapterAtom><ChapterUID>511</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart><ChapterTimeEnd>${third}</ChapterTimeEnd>
   <ChapterDisplay><ChapterString>Part one</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
  <ChapterAtom><ChapterUID>512</ChapterUID><ChapterTimeStart>${two}</ChapterTimeStart><ChapterTimeEnd>${end}</ChapterTimeEnd>
   <ChapterDisplay><ChapterString>Part two</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
 <EditionEntry><EditionFlagOrdered>1</EditionFlagOrdered>
  <ChapterAtom><ChapterUID>513</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart><ChapterTimeEnd>${end}</ChapterTimeEnd>
   <ChapterDisplay><ChapterString>Extended cut</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
</Chapters>
XML
  "$MKVMERGE" -q --no-date -o "$OUT/51 - ordered chapters.mkv" --chapters "$A/f51_chapters.xml" \
    --language 1:eng --language 2:ger --default-track-flag 2:0 "$A/f51.mkv"
}
two_cuts() {   # two_cuts FILE.mkv: file 51's chapters, and a title on each edition, put with mkvpropedit into a file FFmpeg wrote
  local half end; half="$(hms $(( DUR / 2 )))"; end="$(hms "$DUR")"
  cat > "$1.chapters.xml" <<XML
<?xml version="1.0"?>
<Chapters>
 <EditionEntry><EditionUID>5201</EditionUID><EditionFlagDefault>1</EditionFlagDefault><EditionFlagOrdered>1</EditionFlagOrdered>
  <ChapterAtom><ChapterUID>521</ChapterUID><ChapterTimeStart>${half}</ChapterTimeStart><ChapterTimeEnd>${end}</ChapterTimeEnd>
   <ChapterDisplay><ChapterString>The film</ChapterString><ChapterLanguage>eng</ChapterLanguage></ChapterDisplay></ChapterAtom>
 </EditionEntry>
 <EditionEntry><EditionUID>5202</EditionUID>
  <ChapterAtom><ChapterUID>522</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Everything</ChapterString><ChapterLanguage>eng</ChapterLanguage></ChapterDisplay></ChapterAtom>
 </EditionEntry>
</Chapters>
XML
  cat > "$1.tags.xml" <<XML
<?xml version="1.0"?>
<Tags>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue><EditionUID>5202</EditionUID></Targets>
  <Simple><Name>TITLE</Name><String>Full Transfer</String><TagLanguage>eng</TagLanguage></Simple></Tag>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue><EditionUID>5201</EditionUID></Targets>
  <Simple><Name>TITLE</Name><String>Presentation</String><TagLanguage>eng</TagLanguage></Simple></Tag>
</Tags>
XML
  "$MKVPROPEDIT" -q "$1" --chapters "$1.chapters.xml" --tags global:"$1.tags.xml" >/dev/null
  rm -- "$1.chapters.xml" "$1.tags.xml"
  # Each title spelled out as the default for its language (TagDefault 1), as
  # a real file had it, which FFmpeg then shows twice (TITLE and TITLE-eng).
  # MKVToolNix writes no TagDefault, so it goes in over the TagLanguageBCP47
  # of "en" beside it, which is as long.
  "$PYTHON" - "$1" <<'PY'
import sys
with open(sys.argv[1], "r+b") as f:
    data = f.read()
    ietf, default = b"\x44\x7b\x82en", b"\x44\x84\x82\x00\x01"
    assert data.count(ietf) == 2, data.count(ietf)
    f.seek(0)
    f.write(data.replace(ietf, default))
PY
}
f52() {  # Matroska written by FFmpeg, with two editions, one of ordered chapters, each with a title of its own (a TITLE tag aimed at the edition and marked the default for its language). mkvmerge gives the editions of a file it did not write new UIDs and drops those tags, and a job on one was refused over them. An English AAC 5.1 (so AC3 Forge lists it) and a German stereo track to drop.
  local a=(); add a video_in "52 titled editions"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -disposition:a:0 default -disposition:a:1 0 "${MKV[@]}" "$OUT/52 - titled editions.mkv"
  two_cuts "$OUT/52 - titled editions.mkv"
}
f53() {  # File 52 with its default track French and tagged fra, which mkvmerge would write back as fre, so where it is kept FFmpeg writes the file. That dropped the second edition and the ordered flag, and the next re-check made the file an MP4.
  local a=(); add a video_in "53 editions written by ffmpeg"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 \
    -metadata:s:a:0 language=fra -metadata:s:a:1 language=ger -disposition:a:0 default -disposition:a:1 0 "${MKV[@]}" "$OUT/53 - editions written by ffmpeg.mkv"
  two_cuts "$OUT/53 - editions written by ffmpeg.mkv"
}

f54() {  # Matroska mkvmerge made of an MP4 with a comment: since its version 76 it writes the MP4's comment and encoder as tags naming their level (MOVIE/COMMENT and MOVIE/ENCODER to FFmpeg, which writes neither into an MP4), and such a file was left alone over tags an MP4 cannot hold. An English AAC 5.1, so AC3 Forge lists it.
  local a=(); add a video_in "54 mp4 through mkvmerge"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -c:a aac -ac:a:0 6 -metadata:s:a:0 language=eng \
    -metadata "title=The Remuxed Film" -metadata "comment=From an MP4" "$A/f54.mp4"
  "$MKVMERGE" -q --no-date -o "$OUT/54 - mp4 through mkvmerge.mkv" "$A/f54.mp4"
}
f55() {  # Matroska with tags FFmpeg shows twice: its own title and an English TITLE tag that says the same (title and TITLE-eng), and an English comment marked the default for its language (COMMENT and COMMENT-eng). An MP4 holds both under the plain names, and such a file was left alone. A revert or a job that stays Matroska leaves the mark out, and the comment is then shown as COMMENT-eng alone: check 14 holds that to the same plan. An English AAC 5.1 and a German stereo track to drop.
  local a=(); add a video_in "55 tags shown twice"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 "$A/f55.mkv"
  cat > "$A/f55_tags.xml" <<XML
<?xml version="1.0"?>
<Tags>
 <Tag><Targets/><Simple><Name>TITLE</Name><String>The Film Named Twice</String><TagLanguage>eng</TagLanguage></Simple></Tag>
 <Tag><Targets/><Simple><Name>COMMENT</Name><String>Said once</String><TagLanguage>eng</TagLanguage></Simple></Tag>
</Tags>
XML
  "$MKVMERGE" -q --no-date -o "$OUT/55 - tags shown twice.mkv" --title "The Film Named Twice" \
    --global-tags "$A/f55_tags.xml" --language 1:eng --language 2:ger --default-track-flag 2:0 "$A/f55.mkv"
  # The comment's TagDefault, put in as two_cuts puts it.
  "$PYTHON" - "$OUT/55 - tags shown twice.mkv" <<'PY'
import sys
with open(sys.argv[1], "r+b") as f:
    data = f.read()
    ietf, default = b"\x44\x7b\x82en", b"\x44\x84\x82\x00\x01"
    assert data.count(ietf) == 2 and data.count(b"COMMENT") == 1, data.count(ietf)
    f.seek(data.index(ietf, data.index(b"COMMENT")))
    f.write(default)
PY
}
f56() {  # Matroska whose German AC3 5.1 a job drops, beside the English AAC 5.1 AC3 Forge makes an AC3 5.1 of: the same codec, channels and sample rate. Forge's revert capture took its own track for the German one in the sidecar, and a revert put the English audio in the German track's place. A Spanish stereo track goes with the German one, so the sidecar has to be written again for it.
  local a=(); add a video_in "56 forge beside a dropped ac3"; add a tone_in 440; add a tone_in 550; add a tone_in 660
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 -map 3 "${H264[@]}" -c:a aac -c:a:1 ac3 \
    -ac:a:0 6 -ac:a:1 6 -ac:a:2 2 -ar 48000 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -metadata:s:a:2 language=spa \
    -disposition:a:0 default -disposition:a:1 0 -disposition:a:2 0 "${MKV[@]}" "$OUT/56 - forge beside a dropped ac3.mkv"
}
f57() {  # MP4 tagged like an iTunes series episode, with tags FFmpeg cannot write or shows one of (make_itunes.py): two genres, two artists, episode 300, a content rating, a cast. English AAC 5.1, so AC3 Forge lists it, beside German stereo to drop. FFmpeg alone lost those of each that ffprobe does not show without a word, and a job left the file alone over the rest; they are put back after a job, a Forge run and a revert (check 42).
  local a=(); add a video_in "57 itunes episode"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 -ac:a:1 2 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -disposition:a:0 default -disposition:a:1 0 \
    -f mp4 "$A/f57.mp4"
  "$PYTHON" "$SCRIPT_DIR/make_itunes.py" "$A/f57.mp4" "$A/cover.jpg" "$OUT/57 - itunes episode.mp4"
}
f58() {  # Matroska FFmpeg made of an MP4, whose brands it holds as tags (MAJOR_BRAND mp42, COMPATIBLE_BRANDS), with no title. Every MP4 a job writes has brands of its own, so a job counted these as lost and failed. Without a title the file has no tag of its own, and nothing is looked for before the job; one with a title was left alone, which no check here sees. German stereo to drop.
  local a=(); add a video_in "58 made from an mp4"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -disposition:a:0 default -disposition:a:1 0 \
    -f mp4 -brand mp42 "$A/f58.mp4"
  "${FF[@]}" -i "$A/f58.mp4" -map 0 -c copy "${MKV[@]}" "$OUT/58 - made from an mp4.mkv"
}
f59() {  # H.264 AVI from x264, tagged H264, with B-frames as x264 usually writes them (-bf, as the ultrafast preset turns them off) -> stays AVI, as FFmpeg cannot time those frames for an MP4.
  local a=(); add a video_in "59 h264 avi with b-frames"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -bf 2 -c:a libmp3lame -b:a 96k \
    "$OUT/59 - h264 with b-frames.avi"
}
f60() {  # H.264 AVI from x264, tagged H264, without B-frames -> converts to MP4. The MP4 stores H.264 by length and the AVI had start codes, which FFmpeg demands under this tag, so a revert has to put them back.
  local a=(); add a video_in "60 h264 avi without b-frames"
  "${FF[@]}" "${a[@]}" -map 0 "${H264[@]}" -r 24 "$A/f60.h264"
  a=(); add a tone_in 440
  "${FF[@]}" -r 24 -i "$A/f60.h264" "${a[@]}" -map 0 -map 1 -c:v copy -c:a ac3 \
    "$OUT/60 - h264 without b-frames.avi"
}
f61() {  # The same in HEVC, tagged H265. FFmpeg writes it back without start codes under any tag, and the AVI then plays as one broken frame.
  local a=(); add a video_in "61 hevc avi without b-frames"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -c:v libx265 -preset ultrafast -crf 32 -pix_fmt yuv420p \
    -g 48 -x265-params log-level=error:bframes=0 -tag:v H265 -c:a ac3 \
    "$OUT/61 - hevc without b-frames.avi"
}
f62() {  # Matroska series episode whose title is both the file's own and a tag that names its level (EPISODE/TITLE), beside the show's (COLLECTION/TITLE), and a German track to drop. The show's counted as another title for the MP4, which holds it as its show, so the file was left alone as losing the episode's.
  local a=(); add a video_in "62 episode titled twice"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac "$A/f62.mkv"
  "$MKVMERGE" -q --no-date -o "$OUT/62 - episode titled twice.mkv" --title "The Episode" \
    --global-tags "$A/f42_tags.xml" --language 1:eng --language 2:ger --default-track-flag 2:0 "$A/f62.mkv"
}
f63() {  # Windows Media with H.264 and B-frames (-bf, as in file 59), whose AC3 could go to MP4 -> stays .wmv, as FFmpeg cannot tell when a WMV's frames are shown, and still loses its German track.
  local a=(); add a video_in "63 h264 wmv with b-frames"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -bf 2 -c:a ac3 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -f asf "$OUT/63 - h264 with b-frames.wmv"
}

f64() {  # H.264 AVI with B-frames, as file 59, whose AAC 5.1 AC3 Forge could work from -> stays AVI and is not offered, as FFmpeg cannot copy AAC from one AVI into another at the right times.
  local a=(); add a video_in "64 h264 avi with aac"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -bf 2 -c:a aac -ac 6 \
    "$OUT/64 - h264 with aac.avi"
}

f65() {  # H.264 AVI with an SRT inside, as AVI-Mux GUI writes one (make_gab2.py) -> left as it is, as FFmpeg can misread the start of one, and can write no text subtitle back into an AVI.
  local a=(); add a video_in "65 h264 avi with srt"; add a tone_in 440
  "${FF[@]}" "${a[@]}" -map 0 -map 1 "${H264[@]}" -bf 2 -c:a libmp3lame -b:a 96k "$A/f65.avi"
  "$PYTHON" "$SCRIPT_DIR/make_gab2.py" "$A/f65.avi" "$A/eng.srt" "$OUT/65 - srt inside.avi"
}

f66() {  # MP4 with closed captions (CEA-608) as a track of their own, as a film from iTunes has, a German track, a text subtitle and AAC 5.1 AC3 Forge could work from -> left as it is and not offered while the captions' language is kept, as FFmpeg cannot write them into an MP4. Written by its QuickTime muxer, which can, under an MP4's brand.
  local a=(); add a video_in "66 mp4 with captions"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -i "$A/eng.srt" -i "$A/captions.scc" -map 0 -map 1 -map 2 -map 3 -map 4 "${H264[@]}" \
    -c:a aac -ac:a:0 6 -c:s:0 mov_text -c:s:1 copy -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -metadata:s:s:0 language=eng -metadata:s:s:1 language=eng -movflags +faststart -f mov -brand mp42 \
    "$OUT/66 - closed captions.mp4"
}

f67() {  # Matroska with plain English (en, as mkvmerge writes it) and German audio, both marked default: with only en-GB kept neither is in the list, both were kept, and the MP4 was queued again to drop the German (r02, check 7).
  local a=(); add a video_in "67 english from nowhere"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac 2 "$A/f67.mkv"
  "$MKVMERGE" -q --no-date -o "$OUT/67 - english without a region.mkv" \
    --language 1:en --language 2:de --default-track-flag 1:1 --default-track-flag 2:1 "$A/f67.mkv"
}

f68() {  # Blu-ray .m2ts with a PGS subtitle and German LPCM beside the English AC3 -> left as it is while either is kept, as FFmpeg writes both into a TS as data nothing reads, and says so in a warning only.
  local a=(); add a video_in "68 bluray pgs and lpcm"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -i "$A/pgs.sup" -map 0 -map 1 -map 2 -map 3 "${H264[@]}" \
    -c:a:0 ac3 -c:a:1 pcm_bluray -ac 2 -c:s copy -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -f mpegts -mpegts_m2ts_mode 1 "$OUT/68 - bluray pgs and lpcm.m2ts"
}

# Files 69 to 71, and 73, are films mkvmerge took from an AVI and stored as the
# AVI did, in the order their frames are decoded, with nothing that says when
# each is shown. H.264 it stores so only when told to. Each has a German track to drop.
as_in_avi() {  # as_in_avi NAME OUTPUT [MKVMERGE_OPTION..]: $A/NAME.avi with the sound in $A/NAME.mka, English then German
  local name="$1" out="$2"; shift 2
  "$MKVMERGE" -q --no-date "$@" -o "$OUT/$out" "$A/$name.avi" --language 0:eng --language 1:ger \
    --default-track-flag 1:0 "$A/$name.mka"
}
f69() {  # Xvid with B-frames, and AAC 5.1 AC3 Forge could work from -> processed as any film is, FFmpeg working out when each frame is shown. Without that an MP4 had them in the wrong order, and anything that wrote a Matroska failed.
  local a=(); add a video_in "69 xvid mkv from an avi"
  "${FF[@]}" "${a[@]}" -c:v mpeg4 -vtag XVID -bf 2 -q:v 5 "$A/f69.avi"
  a=(); add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -c:a:0 aac -ac:a:0 6 -c:a:1 ac3 "$A/f69.mka"
  as_in_avi f69 "69 - xvid from an avi.mkv"
}
f70() {  # Xvid whose B-frames are packed, as file 29 has them -> left as it is, as FFmpeg cannot work the times out.
  local a=(); add a video_in "70 packed xvid mkv from an avi"
  "${FF[@]}" "${a[@]}" -c:v libxvid -bf 2 -q:v 5 "$A/f70.avi"
  a=(); add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -c:a:0 aac -ac:a:0 6 -c:a:1 ac3 "$A/f70.mka"
  as_in_avi f70 "70 - packed xvid from an avi.mkv"
}
f71() {  # H.264 with B-frames, as file 59 has it in an AVI -> left as it is, for the same reason.
  local a=(); add a video_in "71 h264 mkv from an avi"
  "${FF[@]}" "${a[@]}" "${H264[@]}" -bf 2 "$A/f71.avi"
  a=(); add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -c:a ac3 "$A/f71.mka"
  as_in_avi f71 "71 - h264 from an avi.mkv" --engage allow_avc_in_vfw_mode
}

f72() {  # The same film as an earlier version left it: its English LPCM and PGS copied into a TS by FFmpeg, whole and without a label, beside English and German AC3 -> left as it is, as a job would take both out. No AAC 5.1: a TS keeps no marker on what AC3 Forge adds, which check 21 looks for.
  local a=(); add a video_in "72 bluray tracks unlabelled"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -i "$A/pgs.sup" -map 0 -map 1 -map 2 -map 1 -map 3 "${H264[@]}" \
    -c:a ac3 -c:a:2 pcm_bluray -ac 2 -c:s copy \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger -metadata:s:a:2 language=eng \
    -f mpegts -mpegts_m2ts_mode 1 "$A/f72.m2ts"
  "${FF[@]}" -i "$A/f72.m2ts" -map 0 -c copy -f mpegts "$OUT/72 - bluray tracks unlabelled.ts" 2>/dev/null
}

f73() {  # File 69's kind of film, with sound that starts 0.7 s after the picture, and a German track to drop -> processed as any film is, with everything where it was. FFmpeg took the sound's start for the film's, so an MP4 hid the picture before it and a revert left it out. The AAC comes from a file of its own, as mkvmerge then notes no encoder delay: with one, the AAC of any film whose sound starts late plays its 23 ms of silence in the MP4, which check 29 counts as an earlier start.
  local a=(); add a video_in "73 xvid mkv with late sound"
  "${FF[@]}" "${a[@]}" -c:v mpeg4 -vtag XVID -bf 2 -q:v 5 "$A/f73.avi"
  a=(); add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -c:a aac -ac 6 "$A/f73.aac" -map 1 -c:a ac3 "$A/f73.ac3"
  "$MKVMERGE" -q --no-date -o "$OUT/73 - xvid with late sound.mkv" "$A/f73.avi" --language 0:eng --sync 0:700 "$A/f73.aac" \
    --language 0:ger --default-track-flag 0:0 --sync 0:700 "$A/f73.ac3"
}

f74() {  # An encrypted MP4, as a streaming download that was never decrypted, with a German track to drop and no fast start -> left as it is, as a job would write it without what its key needs. The key is made up, and nothing here uses it again.
  local a=(); add a video_in "74 encrypted mp4"; add a tone_in 440; add a tone_in 550
  "${FF[@]}" "${a[@]}" -map 0 -map 1 -map 2 "${H264[@]}" -c:a aac -ac:a:0 6 \
    -metadata:s:a:0 language=eng -metadata:s:a:1 language=ger \
    -encryption_scheme cenc-aes-ctr -encryption_key 00112233445566778899aabbccddeeff \
    -encryption_kid 0f0e0d0c0b0a09080706050403020100 "$OUT/74 - encrypted.mp4"
}

for n in $(seq -w 1 74); do
  log "Building file $n"
  "f$n" || die "file $n failed"
done

# ── Folder layout: extras, excludes, existing sidecars ───────────────────────
# Copies (not links: Remuxarr rewrites files in place) of small files above.
# None of these are new media — they exercise exclude.py and the sidecar
# rules, which look at names and folders, never at the content.
log "Building the folder layout"
L="$OUT/layout"
mv_copy() { mkdir -p "$(dirname "$2")"; cp -- "$OUT/$1" "$2"; }
M="$L/Movies/Test Movie (2024)"
mv_copy "03 - webdl typical.mkv"  "$M/Test Movie (2024).mkv"
srt "$M/Test Movie (2024).en.srt" "Existing sidecar (as if Bazarr downloaded it)"
mv_copy "02 - no faststart.mp4"   "$M/Test Movie (2024)-trailer.mp4"           # extras suffix -> skipped
mv_copy "02 - no faststart.mp4"   "$M/sample.mp4"                                # extras name -> skipped
mv_copy "02 - no faststart.mp4"   "$M/Featurettes/Making Of.mp4"                 # extras folder -> skipped
mv_copy "02 - no faststart.mp4"   "$M/Plex Versions/Optimized for TV/Test Movie (2024).mp4"  # -> skipped
mv_copy "02 - no faststart.mp4"   "$L/Movies/Shorts/A Short Film (2019).mp4"    # collection named Shorts -> processed
mv_copy "02 - no faststart.mp4"   "$L/Movies/Shorts/Another Short (2021).mp4"
mv_copy "02 - no faststart.mp4"   "$L/TV/Extras/Season 01/Extras - S01E01 - Andy Millman.mp4"  # sitcom called Extras -> processed
mv_copy "04 - subtitle naming.mkv" "$L/TV/Show.dub/Season 01/Show.dub.S01E01.mkv"  # .dub. in the stem must not tag sidecars
mv_copy "02 - no faststart.mp4"   "$L/TV/Anime/Season 01/Anime - S01E01 - trailer.mp4"  # ends ' trailer' with a space -> processed
mv_copy "02 - no faststart.mp4"   "$L/TV/Extras/Extras - S00E01 - Christmas Special.mp4"  # folder named Extras holds seasons -> a show, processed
mv_copy "02 - no faststart.mp4"   "$L/TV/Some Show/Season 01/Some Show - S01E01.mp4"
mv_copy "02 - no faststart.mp4"   "$L/TV/Some Show/Featurettes/Behind the Scenes.mp4"  # beside season folders -> skipped
C="$L/Movies/Collision (2023)"                                    # Collision.mkv converts to Collision.mp4,
mv_copy "24 - matroska named mp4.mp4" "$C/Collision (2023).mkv"  # which is already taken by a different
mv_copy "01 - clean faststart.mp4"    "$C/Collision (2023).mp4"  # file -> the job is refused, nothing overwritten

rm -rf -- "$A"
log "Done: $(find "$OUT" -type f | wc -l) files, $(du -sh "$OUT" | cut -f1)"
