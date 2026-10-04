import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { KeyReveal } from "./key-reveal";

describe("KeyReveal", () => {
  it("shows the secret, copies it and confirms", async () => {
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    const onDone = vi.fn();
    render(<KeyReveal secret="pv_test_abcd1234_SECRET" onDone={onDone} />);

    expect(screen.getByTestId("api-key-secret")).toHaveTextContent("pv_test_abcd1234_SECRET");
    expect(screen.getByText(/will not be shown again/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /copy api key/i }));
    expect(writeText).toHaveBeenCalledWith("pv_test_abcd1234_SECRET");

    await user.click(screen.getByRole("button", { name: /stored the key/i }));
    expect(onDone).toHaveBeenCalledOnce();
  });

  it("explains when the clipboard is unavailable", async () => {
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    render(<KeyReveal secret="pv_test_x" onDone={() => {}} />);
    await user.click(screen.getByRole("button", { name: /copy api key/i }));
    expect(await screen.findByText(/clipboard unavailable/i)).toBeInTheDocument();
  });
});
