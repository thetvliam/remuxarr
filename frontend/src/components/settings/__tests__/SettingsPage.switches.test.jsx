/**
 * SettingsPage — a section that is switched off shows only its switch.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * Sonarr, Radarr, Plex and email each have a switch, and while it is off
 * their other settings filled the page without doing anything. They are
 * hidden now, which can go wrong in two ways that nobody would be told of.
 * Something that still works could be hidden with them: webhooks are accepted
 * whatever the switch says, and the two Container Paths translate them. And
 * what was typed into a box that is no longer there could be lost.
 *
 * The names in SWITCHES are checked against the real schema by
 * tests/test_settings_schema.py. The schema here is a copy, cut to the
 * sections that have a switch.
 *
 * Verified by mutation, 30 applied, 30 killed. Without this file 29 of them
 * survived every test that renders the page. The other, a section hidden
 * whose switch has no value, was already caught by those whose settings
 * name no switch.
 *
 *   hiding     nothing hidden; by the saved switch; where the switch has no
 *              value; the switch hidden too; Test Connection, Add Webhook or
 *              the paused emails' banner left; each of the five sections left
 *              out; the backlog hidden by its own switch; switching off
 *              clearing the boxes
 *   the paths  hidden with the rest; in view while empty; a saved one, or one
 *              not yet saved, not counted; both needed; only the one that is
 *              filled in kept; Sonarr's not kept, or Radarr's
 *   the lines  none; the switch's under every setting, only while it is off,
 *              without the word that there is more, or naming the wrong app;
 *              the paths' missing, or under both; one given and not drawn
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SettingsPage } from "../SettingsPage";
import { ThemeProvider } from "../../../theme";

const GROUPS = {
  "Sonarr": [
    ["sonarr_enabled", "Enable Sonarr Integration", "boolean"],
    ["sonarr_url", "Sonarr URL", "string"],
    ["sonarr_api_key", "Sonarr API Key", "string"],
    ["sonarr_path_prefix_remote", "Sonarr's Container Path", "string"],
    ["sonarr_path_prefix_local", "Remuxarr's Container Path for TV", "string"],
  ],
  "Radarr": [
    ["radarr_enabled", "Enable Radarr Integration", "boolean"],
    ["radarr_url", "Radarr URL", "string"],
    ["radarr_api_key", "Radarr API Key", "string"],
    ["radarr_path_prefix_remote", "Radarr's Container Path", "string"],
    ["radarr_path_prefix_local", "Remuxarr's Container Path for Movies", "string"],
  ],
  "Plex": [
    ["plex_enabled", "Enable Plex Notifications", "boolean"],
    ["plex_url", "Plex URL", "string"],
    ["plex_token", "Plex Token", "string"],
    ["plex_path_mappings", "Plex Path Mappings", "string_list"],
  ],
  "Plex Analyze Backlog": [
    ["plex_analyze_backlog_enabled", "Enable Analyze Backlog", "boolean"],
    ["plex_analyze_window_start", "Analyze Window Start", "string"],
    ["plex_analyze_window_end", "Analyze Window End", "string"],
  ],
  "Email": [
    ["email_enabled", "Enable Email Notifications", "boolean"],
    ["email_smtp_host", "SMTP Host", "string"],
    ["email_failure_threshold", "Consecutive Failure Threshold", "integer"],
  ],
};
const SCHEMA = Object.entries(GROUPS).flatMap(([group, fields]) =>
  fields.map(([key, label, type]) => ({ key, label, type, group })));
const labels = (...groups) => groups.flatMap((g) => GROUPS[g].map(([, label]) => label));
const switchOf = (group) => GROUPS[group][0][1];

/** A fresh install's settings: every switch off, nothing filled in. */
const FRESH = Object.fromEntries(SCHEMA.map(({ key, type }) =>
  [key, { boolean: false, string: "", string_list: [], integer: 5 }[type]]));
const ON = { sonarr_enabled: true, radarr_enabled: true, plex_enabled: true, email_enabled: true };

/** Open the category with these settings saved. Returns what it asks for. */
const open = async (category, saved) => {
  const seen = { gets: [], puts: [] };
  let stored = { ...FRESH, ...saved };
  vi.stubGlobal("fetch", vi.fn(async (url, { method = "GET", body } = {}) => {
    const path = String(url);
    if (method === "PUT") {
      seen.puts.push(JSON.parse(body));
      stored = { ...stored, ...JSON.parse(body) };
    } else {
      seen.gets.push(path);
    }
    const reply = path.includes("/schema") ? SCHEMA
      : path.includes("/notifications/state") ? { tripped: true, consecutive_failures: 5 }
      : /\/api\/settings\/$/.test(path) ? stored
      : { count: 3 };
    return { ok: true, status: 200, json: async () => structuredClone(reply) };
  }));
  localStorage.setItem("remuxarr.settingsCategory", category);
  render(<ThemeProvider><SettingsPage api="" toast={() => {}} /></ThemeProvider>);
  await screen.findAllByRole("switch");
  return seen;
};

/** The settings on the page, by name and in order. A row's name is a button. */
const shown = () => SCHEMA.map(({ label }) => label)
  .filter((label) => screen.queryByText(label, { selector: "button" }));
const buttons = (name) => screen.queryAllByRole("button", { name }).length;
const headings = () => screen.getAllByRole("heading").map((h) => h.textContent);
const upper = (names) => names.map((name) => name.toUpperCase());
const press = (group) => act(async () => {
  fireEvent.click(screen.getByRole("switch", { name: switchOf(group) }));
});
const type = (label, value) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const save = () => act(async () => {
  fireEvent.click(screen.getByRole("button", { name: "SAVE CHANGES" }));
});

afterEach(() => localStorage.removeItem("remuxarr.settingsCategory"));

describe("SettingsPage — a section that is switched off", () => {
  it.each([
    ["Sonarr", "integrations", ["Sonarr", "Radarr", "Plex"], ["Sonarr"], 1, 1],
    ["Radarr", "integrations", ["Sonarr", "Radarr", "Plex"], ["Radarr"], 1, 1],
    ["Plex", "integrations", ["Sonarr", "Radarr", "Plex"], ["Plex", "Plex Analyze Backlog"], 1, 0],
    ["Email", "notifications", ["Email"], ["Email"], 1, 0],
  ])("%s shows its switch alone, and the rest as soon as that is on", async (
    name, category, sections, opened, tests, webhooks) => {
    await open(category, {});
    const switches = sections.map(switchOf);
    const alone = () => {
      expect(shown()).toEqual(switches);
      expect(headings()).toEqual(upper(sections));
      expect([buttons("TEST CONNECTION"), buttons("ADD WEBHOOK")]).toEqual([0, 0]);
    };
    alone();

    await press(name);
    expect(shown()).toEqual(sections.flatMap((s) => (s === name ? labels(...opened) : [switchOf(s)])));
    expect(headings()).toEqual(upper(sections.flatMap((s) => (s === name ? opened : [s]))));
    expect([buttons("TEST CONNECTION"), buttons("ADD WEBHOOK")]).toEqual([tests, webhooks]);

    await press(name);
    alone();
  });

  it("asks for neither status line while its section is hidden", async () => {
    /* The breaker's banner says that emails are paused, which is no news to
     * someone who has turned them off. */
    const paused = /Failure notifications are paused/;
    const asked = ({ gets }) => gets.filter((path) => !path.startsWith("/api/settings/"));

    expect(asked(await open("integrations", {}))).toEqual([]);
    cleanup();
    expect(asked(await open("notifications", {}))).toEqual([]);
    expect(screen.queryByText(paused)).toBeNull();
    cleanup();

    expect(asked(await open("integrations", ON))).toEqual(["/api/plex/backlog"]);
    cleanup();
    expect(asked(await open("notifications", ON))).toEqual(["/api/notifications/state"]);
    expect(await screen.findByText(paused)).toBeInTheDocument();
  });

  it("keeps what is in its boxes, saved or not", async () => {
    const { puts } = await open("integrations", {
      ...ON, sonarr_url: "http://sonarr:8989", sonarr_api_key: "abc" });
    type("Sonarr URL", "http://tower:8989");

    await press("Sonarr");
    expect(screen.queryByLabelText("Sonarr URL")).toBeNull();
    await press("Sonarr");
    expect(screen.getByLabelText("Sonarr URL")).toHaveValue("http://tower:8989");
    expect(screen.getByLabelText("Sonarr API Key")).toHaveValue("abc");

    await press("Sonarr");
    await save();
    expect(puts).toEqual([{ sonarr_enabled: false, sonarr_url: "http://tower:8989" }]);
  });

  it("hides nothing for want of its switch's value", async () => {
    await open("integrations", { sonarr_enabled: undefined });

    expect(shown()).toEqual([...labels("Sonarr"), switchOf("Radarr"), switchOf("Plex")]);
  });
});

describe("SettingsPage — the Container Paths of a section that is switched off", () => {
  const PATHS = {
    Sonarr: ["sonarr_path_prefix_remote", "sonarr_path_prefix_local"],
    Radarr: ["radarr_path_prefix_remote", "radarr_path_prefix_local"],
  };
  /** Both paths of `app` in view, and nothing else but the switches. */
  const kept = (app) => ["Sonarr", "Radarr", "Plex"].flatMap((group) =>
    (group === app ? [switchOf(group), ...labels(group).slice(3)] : [switchOf(group)]));

  it.each([
    ["Sonarr", PATHS.Sonarr[0]],
    ["Sonarr", PATHS.Sonarr[1]],
    ["Radarr", PATHS.Radarr[0]],
    ["Radarr", PATHS.Radarr[1]],
  ])("%s's stay, both of them, while %s is filled in", async (app, key) => {
    /* Webhooks go through them with the switch off as well. One alone does
     * nothing, and the empty box beside it is what shows that. */
    await open("integrations", { [key]: "/tv" });

    expect(shown()).toEqual(kept(app));
    expect([buttons("TEST CONNECTION"), buttons("ADD WEBHOOK")]).toEqual([0, 0]);
  });

  it("stay when they were typed and not yet saved", async () => {
    await open("integrations", { sonarr_enabled: true });
    type("Sonarr's Container Path", "/tv");

    await press("Sonarr");

    expect(shown()).toEqual(kept("Sonarr"));
  });

  it("stay while one is cleared to be typed again, and go once that is saved", async () => {
    await open("integrations", { sonarr_path_prefix_remote: "/tv" });

    type("Sonarr's Container Path", "");
    expect(shown()).toEqual(kept("Sonarr"));

    await save();
    await waitFor(() => expect(shown()).toEqual(["Sonarr", "Radarr", "Plex"].map(switchOf)));
  });
});

describe("SettingsPage — the line under a switch's name", () => {
  const LINES = {
    Sonarr: "Lets Remuxarr tell Sonarr about the files it changes, and add the webhook that "
          + "sends Sonarr's imports here. More settings show while this is on.",
    Radarr: "Lets Remuxarr tell Radarr about the files it changes, and add the webhook that "
          + "sends Radarr's imports here. More settings show while this is on.",
    Plex:   "Lets Remuxarr have Plex refresh a folder when a file in it has changed. More "
          + "settings show while this is on.",
    Email:  "Lets Remuxarr email you when a job fails. More settings show while this is on.",
  };
  const WEBHOOKS = "Webhooks use the two Container Paths even while the integration is off.";
  /** What stands under each setting's name, for those that have something. */
  const lines = () => Object.fromEntries(shown().flatMap((label) => {
    const name = screen.getByText(label, { selector: "button" });
    const text = name.parentElement.textContent.slice(label.length);
    return text ? [[label, text]] : [];
  }));
  const only = (...groups) => Object.fromEntries(groups.map((g) => [switchOf(g), LINES[g]]));

  it.each([
    ["integrations", ["Sonarr", "Radarr", "Plex"]],
    ["notifications", ["Email"]],
  ])("says what it is for, the same on and off: %s", async (category, groups) => {
    /* On a phone it is above the switch, which moved up from under the thumb
     * that pressed it when the line became shorter. */
    await open(category, {});
    expect(lines()).toEqual(only(...groups));

    for (const group of groups) await press(group);
    expect(lines()).toEqual(only(...groups));
  });

  it("is joined by why the Container Paths are there while the switch is off", async () => {
    await open("integrations", { sonarr_path_prefix_local: "/media/tv" });
    expect(lines()).toEqual({
      ...only("Sonarr", "Radarr", "Plex"), "Sonarr's Container Path": WEBHOOKS });

    await press("Sonarr");
    expect(lines()).toEqual(only("Sonarr", "Radarr", "Plex"));
  });
});
