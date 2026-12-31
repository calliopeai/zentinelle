import { UIProvider, type LinkProps } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { PostureTopbar } from "./PostureTopbar";

function TestLink({ href, children, ...props }: LinkProps) {
  return (
    <a href={href} {...props}>
      {children}
    </a>
  );
}

function renderTopbar(ui: React.ReactElement) {
  return render(<UIProvider link={TestLink}>{ui}</UIProvider>);
}

describe("PostureTopbar", () => {
  it("renders the ENFORCING posture badge, approvals link, and command palette trigger", async () => {
    const user = userEvent.setup();
    const onOpenCommandPalette = vi.fn();

    renderTopbar(
      <PostureTopbar
        posture="enforcing"
        pendingApprovals={3}
        onOpenCommandPalette={onOpenCommandPalette}
      />,
    );

    expect(screen.getByTestId("posture-badge")).toHaveTextContent("ENFORCING");
    const approvalsLink = screen.getByRole("link", {
      name: "Pending approvals (3)",
    });
    expect(approvalsLink).toHaveAttribute("href", "/agents/approvals");

    await user.click(
      screen.getByRole("button", { name: "Open command palette" }),
    );
    expect(onOpenCommandPalette).toHaveBeenCalledTimes(1);
  });

  it("supports shadow and degraded postures", () => {
    const { rerender } = renderTopbar(
      <PostureTopbar posture="shadow" onOpenCommandPalette={() => {}} />,
    );
    expect(screen.getByTestId("posture-badge")).toHaveTextContent("SHADOW");

    rerender(
      <UIProvider link={TestLink}>
        <PostureTopbar posture="degraded" onOpenCommandPalette={() => {}} />
      </UIProvider>,
    );
    expect(screen.getByTestId("posture-badge")).toHaveTextContent("DEGRADED");
  });
});
