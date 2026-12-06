/**
 * Toasts — a setting's name in a toast is shown as a chip.
 *
 * What goes into the stack is covered by useAppData's and useActions'
 * tests. This pins only that a toast's message goes through SettingText,
 * as every other place showing text that can name a setting does.
 *
 * Verified by mutation: the message shown as it is, so a setting's name in
 * it is no chip, survived the unchanged 817-test suite and is killed here.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Toasts } from "../Toasts";
import { ThemeProvider } from "../../../theme";

describe("Toasts", () => {
  it("shows a setting's name in a message as a chip", () => {
    render(
      <ThemeProvider>
        <Toasts items={[{ id: 1, tone: "preview",
                          msg: "Dry run: saved, applied once ⟦Dry Run Mode⟧ is off" }]} />
      </ThemeProvider>,
    );

    expect(screen.getByText("Dry Run Mode").style.whiteSpace).toBe("nowrap");
    expect(screen.getByRole("status").textContent)
      .toBe("Dry run: saved, applied once Dry Run Mode is off");
  });
});
