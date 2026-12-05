/**
 * SettingsPage — a setting's help text shows the settings it names as chips.
 *
 * The descriptions come from the schema, which marks each setting a
 * description names (app/core/setting_refs.py, and test_setting_refs.py for
 * which names are marked). This pins only that the page shows a description
 * through SettingText, so a marked name is drawn as one.
 *
 * Verified by mutation: the description shown as it is, so a marked name is
 * no chip, survived the unchanged 830-test suite and is killed here.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SettingsPage } from "../SettingsPage";
import { ThemeProvider } from "../../../theme";

const SCHEMA = [
  { key: "auto_start_jobs", label: "Auto-Start Processing", type: "boolean", group: "Worker",
    description: "Start queued jobs without waiting. Nothing is written to a "
                 + "file while ⟦Dry Run Mode⟧ is on." },
];

afterEach(() => vi.unstubAllGlobals());

describe("SettingsPage — setting names in a description", () => {
  it("shows a setting a description names as a chip", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const u = String(url);
      const body = u.includes("/api/settings/schema") ? SCHEMA
        : u.match(/\/api\/settings\/?$/) ? { auto_start_jobs: true }
        : { value: null, count: 0 };
      return { ok: true, status: 200, json: async () => structuredClone(body) };
    }));
    localStorage.setItem("remuxarr.settingsCategory", "worker");
    render(<ThemeProvider><SettingsPage api="" toast={() => {}} /></ThemeProvider>);

    fireEvent.click(await screen.findByTitle("Show description"));

    expect(screen.getByText("Dry Run Mode").style.whiteSpace).toBe("nowrap");
  });
});
