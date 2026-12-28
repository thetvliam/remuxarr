import { useEffect, useRef, useState } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { ActionRow } from "./ActionRow";

/* ── Add the webhook in Sonarr or Radarr ───────────────────────────────────
 * Sonarr's URL and API key let Remuxarr call Sonarr, which is not the same as
 * Sonarr sending its imports here. That takes a webhook in Sonarr, which this
 * page said only in a setting's description, closed until it is clicked open
 * (issue #84). So the text here needs no click, and while the section's
 * switch is off and all this is hidden, the line beside the switch names the
 * webhook (SWITCHES in SettingsPage).
 *
 * `ready` is whether the URL and API key are saved. The backend uses the
 * saved ones, so while an edit to either is on screen it would use the old.
 *
 * The result stays until the next press or edit, as an error says what to
 * change. On a phone it comes under the button, often past the bottom of the
 * screen, so the page moves just far enough to show it. */

/** Where this page is open, as the first guess at where Sonarr finds
 *  Remuxarr. The backend has none: Docker maps the port, and a container has
 *  a name of its own. Nothing for localhost, which in Sonarr's container is
 *  Sonarr itself. */
const pageAddress = () => {
  const { hostname, origin } = window.location;
  return /^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/.test(hostname) ? "" : origin;
};

export const AddWebhook = ({ api, app, ready }) => {
  const { palette, type, space, radius } = useTheme();
  const [address, setAddress] = useState(pageAddress);
  const [busy,    setBusy]    = useState(false);
  const [result,  setResult]  = useState(null);   // { status, message }
  const resultRef = useRef(null);

  // Called optionally because jsdom has no scrollIntoView.
  useEffect(() => {
    resultRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [result]);

  const off = !ready || busy || !address.trim();

  const add = async () => {
    if (off) return;
    setBusy(true);
    setResult(null);
    try {
      const r = await fetch(`${api}/api/settings/add-webhook/${app.toLowerCase()}`, {
        method:  "POST",
        headers: { "Content-Type": "application/json" },
        body:    JSON.stringify({ address }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setResult(await r.json());
    } catch (err) {
      console.error("Adding the webhook failed", err);
      setResult({ status: "error", message: `No answer from Remuxarr (${err.message}).` });
    }
    setBusy(false);
  };

  const color = off ? palette.muted : palette.amber;
  const tone  = { added: palette.green, exists: palette.green, incomplete: palette.amber };

  return (
    <>
    <ActionRow
    title={`${app} Webhook`}
    description={`${app} sends its imports to Remuxarr through a webhook, set up in ${app}. This adds it there for you. The address is where ${app} finds Remuxarr: your server's IP and port, or Remuxarr's container name if both are on the same custom Docker network.`}
    action={
      <div style={{ flexShrink: 0, width: 220, display: "flex", flexDirection: "column", gap: space.sm }}>
      <input
      type="text"
      inputMode="url"
      autoCapitalize="none"
      autoCorrect="off"
      spellCheck={false}
      aria-label={`Remuxarr's address for ${app}`}
      value={address}
      onChange={e => { setAddress(e.target.value); setResult(null); }}
      onKeyDown={e => { if (e.key === "Enter") add(); }}
      placeholder="http://192.168.1.10:9191"
      style={{
        boxSizing: "border-box",
        width: "100%",
        padding: `${space.xs}px ${space.sm}px`,
        background: palette.bg,
        border: `1px solid ${palette.border}`,
        borderRadius: radius.sm,
        color: palette.text,
        fontFamily: type.family,
        fontSize: type.size.md,
      }}
      />
      <button
      onClick={add}
      disabled={off}
      style={{
        padding: `${space.xs}px ${space.xl}px`,
        background: off ? "transparent" : alpha(palette.amber, ALPHA.low),
        border: `1px solid ${color}`,
        borderRadius: radius.sm,
        color,
        fontSize: type.size.sm,
        fontFamily: type.family,
        fontWeight: type.weight.bold,
        letterSpacing: type.tracking.normal,
        cursor: off ? "not-allowed" : "pointer",
      }}
      >
      {busy ? "ADDING…" : "ADD WEBHOOK"}
      </button>
      </div>
    }
    >
    {!ready && (
      <div style={{ color: palette.muted, fontSize: type.size.md, lineHeight: type.leading.relaxed, marginTop: space.sm }}>
      Fill in {app}'s URL and API key, and save them first.
      </div>
    )}
    </ActionRow>
    {result && (
      <div
      ref={resultRef}
      role="status"
      style={{
        color: tone[result.status] ?? palette.red,
        fontSize: type.size.md,
        lineHeight: type.leading.relaxed,
        overflowWrap: "anywhere",
      }}
      >
      {result.message}
      </div>
    )}
    </>
  );
};
