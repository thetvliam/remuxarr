/**
 * AddWebhook — the button that adds Remuxarr's webhook in Sonarr or Radarr,
 * and the Settings page showing one in each of their groups.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * With Sonarr's URL and API key saved and TEST CONNECTION green, Sonarr still
 * sends nothing here until it has a webhook, which the page said only in a
 * setting's description that is closed until it is clicked open (issue #84).
 * What the button does is the backend's (tests/test_arr_webhook.py). This
 * covers what the page adds: the address it starts with, when the button can
 * be pressed, and that whatever comes of it is seen.
 *
 * Verified by mutation, 29 applied, 29 killed. All of them survived the 1206
 * tests there were before this file:
 *
 *   the button   pressed without the URL and key saved, without an address,
 *                or again while it waits; Enter pressing it all the same, any
 *                key pressing it, Enter not pressing it
 *   the request  the address not sent; always Sonarr's route
 *   the address  localhost filled in; the page's own not filled in
 *   the result   an error status taken for one; waiting for ever; kept through
 *                an edit, or through a press; not brought into view; each of
 *                the four outcomes in another colour; no sign that it waits;
 *                no word on what to save first
 *   the page     none for Sonarr, none for Radarr, one for Plex; the URL, the
 *                key, an empty one or an edit not looked at; the server's
 *                address not passed on
 *
 * ActionRow's two mutants are killed here as well.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AddWebhook } from "../AddWebhook";
import { SettingsPage } from "../SettingsPage";
import { ThemeContext, ThemeProvider, themes } from "../../../theme";
import { stubViewport } from "../../../test/viewport";

const theme = { ...themes.terminal, themeId: "terminal", setThemeId: () => {} };
const HERE = "http://192.168.1.10:9191";

const box = (app = "Sonarr") =>
  screen.getByRole("textbox", { name: `Remuxarr's address for ${app}` });
/** The button that goes with that box. */
const button = (app) => within(box(app).parentElement).getByRole("button");
const type = (text, app) => fireEvent.change(box(app), { target: { value: text } });
const press = (app) => act(async () => { fireEvent.click(button(app)); });

/** Answer the button's request with `reply`, and return the requests made. */
const answer = (reply, { ok = true, status = 200 } = {}) => {
  const sent = [];
  vi.stubGlobal("fetch", vi.fn(async (url, opts) => {
    sent.push([opts.method, String(url), JSON.parse(opts.body)]);
    return { ok, status, json: async () => reply };
  }));
  return sent;
};

const setup = (props) => render(
  <ThemeContext.Provider value={theme}>
    <AddWebhook api="" app="Sonarr" ready {...props} />
  </ThemeContext.Provider>,
);

describe("AddWebhook", () => {
  it.each(["Sonarr", "Radarr"])("asks for %s's webhook, with the address in the box", async (app) => {
    const sent = answer({ status: "added", message: "Added." });
    setup({ app, api: "http://api" });

    type(HERE, app);
    await press(app);

    expect(sent).toEqual([
      ["POST", `http://api/api/settings/add-webhook/${app.toLowerCase()}`, { address: HERE }],
    ]);
  });

  it.each([
    ["http://tower:9191", "http://tower:9191"],
    ["https://remuxarr.example", "https://remuxarr.example"],
    ["http://localhost.example:9191", "http://localhost.example:9191"],
    ["http://localhost:9191", ""],
    ["http://127.0.0.1:9191", ""],
    ["http://[::1]:9191", ""],
  ])("opened at %s, starts with the address \"%s\"", (open, address) => {
    vi.stubGlobal("location", new URL(open));
    setup();

    expect(box()).toHaveValue(address);
  });

  it.each([
    ["added", "green"],
    ["exists", "green"],
    ["incomplete", "amber"],
    ["error", "red"],
  ])("shows the message that comes with \"%s\", in %s", async (status, color) => {
    answer({ status, message: "What came of it." });
    setup();

    type(HERE);
    await press();

    expect(screen.getByRole("status")).toHaveTextContent("What came of it.");
    expect(screen.getByRole("status")).toHaveStyle({ color: theme.palette[color] });
  });

  it("brings the result into view, as it can be below the end of a phone's screen", async () => {
    const shown = [];
    Element.prototype.scrollIntoView = function (options) { shown.push([this.textContent, options]); };
    try {
      answer({ status: "added", message: "Added." });
      setup();

      type(HERE);
      await press();

      expect(shown).toEqual([["Added.", { block: "nearest" }]]);
    } finally {
      delete Element.prototype.scrollIntoView;
    }
  });

  it("says so when Remuxarr itself gives no answer", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    answer({ detail: "Internal Server Error" }, { ok: false, status: 500 });
    setup();

    type(HERE);
    await press();
    expect(screen.getByRole("status")).toHaveTextContent("No answer from Remuxarr (HTTP 500).");

    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await press();
    expect(screen.getByRole("status")).toHaveTextContent("No answer from Remuxarr (Failed to fetch).");
  });

  it("waits for the URL and API key to be saved, and says so", async () => {
    const sent = answer({ status: "added", message: "Added." });
    const { rerender } = setup({ ready: false });
    const note = "Fill in Sonarr's URL and API key, and save them first.";

    type(HERE);

    expect(button()).toBeDisabled();
    expect(screen.getByText(note)).toBeInTheDocument();
    await act(async () => { fireEvent.keyDown(box(), { key: "Enter" }); });
    expect(sent).toEqual([]);

    rerender(
      <ThemeContext.Provider value={theme}><AddWebhook api="" app="Sonarr" ready /></ThemeContext.Provider>,
    );
    expect(button()).toBeEnabled();
    expect(screen.queryByText(note)).toBeNull();
  });

  it("needs an address", () => {
    setup();

    type("  ");
    expect(button()).toBeDisabled();
    type(HERE);
    expect(button()).toBeEnabled();
  });

  it("is pressed by Enter in the box, and by no other key", async () => {
    const sent = answer({ status: "added", message: "Added." });
    setup();
    type(HERE);

    await act(async () => { fireEvent.keyDown(box(), { key: "1" }); });
    expect(sent).toHaveLength(0);
    await act(async () => { fireEvent.keyDown(box(), { key: "Enter" }); });
    expect(sent).toHaveLength(1);
  });

  it("cannot be pressed again while it waits, and can be once it is done", async () => {
    /* Sonarr can take 15 seconds over an address that does not answer. */
    let finish;
    vi.stubGlobal("fetch", vi.fn(() => new Promise((resolve) => { finish = resolve; })));
    setup();
    type(HERE);

    await press();
    expect(button()).toHaveTextContent("ADDING…");
    expect(button()).toBeDisabled();

    await act(async () => {
      finish({ ok: true, json: async () => ({ status: "error", message: "Nothing was added." }) });
    });
    expect(button()).toHaveTextContent("ADD WEBHOOK");
    expect(button()).toBeEnabled();
  });

  it("takes the last result away with the next edit, and with the next press", async () => {
    answer({ status: "error", message: "Nothing was added." });
    setup();
    type(HERE);

    await press();
    type("http://tower:9191");
    expect(screen.queryByRole("status")).toBeNull();

    await press();
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
    await press();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("goes below its text on a phone, beside it on a desktop", () => {
    for (const [width, direction] of [[390, "column"], [1280, "row"]]) {
      stubViewport(width);
      setup();
      expect([width, box().parentElement.parentElement.style.flexDirection]).toEqual([width, direction]);
      cleanup();
    }
  });
});

describe("SettingsPage — Add Webhook", () => {
  const SCHEMA = [
    { key: "sonarr_url", label: "Sonarr URL", type: "string", group: "Sonarr" },
    { key: "sonarr_api_key", label: "Sonarr API Key", type: "string", group: "Sonarr" },
    { key: "radarr_url", label: "Radarr URL", type: "string", group: "Radarr" },
    { key: "radarr_api_key", label: "Radarr API Key", type: "string", group: "Radarr" },
    { key: "plex_url", label: "Plex URL", type: "string", group: "Plex" },
  ];
  const SAVED = {
    sonarr_url: "http://sonarr:8989", sonarr_api_key: "abc",
    radarr_url: "http://radarr:7878", radarr_api_key: "def",
    plex_url: "http://plex:32400",
  };

  /** Open Integrations with `values` saved, and return the buttons' requests. */
  const openPage = async (values) => {
    const sent = [];
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("add-webhook")) sent.push(u);
      const body = u.includes("/api/settings/schema") ? SCHEMA
        : /\/api\/settings\/?$/.test(u) ? structuredClone(values)
        : { value: null, count: 0 };
      return { ok: true, json: async () => body };
    }));
    localStorage.setItem("remuxarr.settingsCategory", "integrations");
    render(<ThemeProvider><SettingsPage api="http://api" toast={() => {}} /></ThemeProvider>);
    await screen.findByLabelText("Sonarr URL");
    return sent;
  };

  afterEach(() => localStorage.removeItem("remuxarr.settingsCategory"));

  it("has one for Sonarr and one for Radarr, and no other", async () => {
    const sent = await openPage(SAVED);

    expect(screen.getAllByRole("button", { name: "ADD WEBHOOK" })).toEqual(
      [button("Sonarr"), button("Radarr")]);
    for (const app of ["Sonarr", "Radarr"]) {
      type(HERE, app);
      await press(app);
    }
    expect(sent).toEqual(["sonarr", "radarr"].map((app) => `http://api/api/settings/add-webhook/${app}`));
  });

  it.each([
    ["sonarr_url", "Sonarr", "Radarr"],
    ["sonarr_api_key", "Sonarr", "Radarr"],
    ["radarr_url", "Radarr", "Sonarr"],
    ["radarr_api_key", "Radarr", "Sonarr"],
  ])("needs %s, saved and with no edit to it on screen", async (key, app, other) => {
    const { label } = SCHEMA.find((field) => field.key === key);
    await openPage(SAVED);
    for (const a of [app, other]) type(HERE, a);
    expect(button(app)).toBeEnabled();

    fireEvent.change(screen.getByLabelText(label), { target: { value: "edited" } });
    expect(button(app)).toBeDisabled();
    expect(button(other)).toBeEnabled();

    fireEvent.change(screen.getByLabelText(label), { target: { value: SAVED[key] } });
    expect(button(app)).toBeEnabled();
    cleanup();

    await openPage({ ...SAVED, [key]: "" });
    for (const a of [app, other]) type(HERE, a);
    expect(button(app)).toBeDisabled();
    expect(button(other)).toBeEnabled();
  });
});
