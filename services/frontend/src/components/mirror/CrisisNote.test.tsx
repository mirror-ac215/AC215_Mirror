// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CrisisPayload } from "@/lib/api/types";
import { CrisisNote } from "./CrisisNote";

const crisis: CrisisPayload = {
  message: "You don't have to face this alone.",
  resources: [
    { name: "988 Suicide & Crisis Lifeline", contact: "call or text 988" },
    { name: "Crisis Text Line", contact: "text HOME to 741741" },
  ],
  review_flag_created: true,
};

afterEach(cleanup);

describe("CrisisNote", () => {
  it("lists every resource from the gateway and links short numbers", () => {
    render(<CrisisNote crisis={crisis} onShowAgain={() => {}} />);
    expect(screen.getByRole("link").getAttribute("href")).toBe("tel:988");
    expect(screen.getByText(/text HOME to 741741/)).toBeTruthy();
  });

  it("reopens the support message", () => {
    const onShowAgain = vi.fn();
    render(<CrisisNote crisis={crisis} onShowAgain={onShowAgain} />);
    fireEvent.click(screen.getByRole("button", { name: "Show the support message again" }));
    expect(onShowAgain).toHaveBeenCalledOnce();
  });
});
