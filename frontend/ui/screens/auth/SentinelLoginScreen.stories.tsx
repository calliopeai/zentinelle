import type { Meta, StoryObj } from "@storybook/react-vite";
import * as React from "react";
import { expect, fn, userEvent, within } from "storybook/test";

import {
  SentinelLoginScreen,
  type SentinelLoginScreenProps,
} from "./SentinelLoginScreen";

function ControlledLogin(
  props: Omit<
    SentinelLoginScreenProps,
    "username" | "password" | "onUsernameChange" | "onPasswordChange"
  >,
) {
  const [username, setUsername] = React.useState("");
  const [password, setPassword] = React.useState("");
  return (
    <SentinelLoginScreen
      {...props}
      username={username}
      password={password}
      onUsernameChange={setUsername}
      onPasswordChange={setPassword}
    />
  );
}

const meta = {
  title: "Screens/Auth/Sentinel login",
  component: SentinelLoginScreen,
  parameters: { layout: "fullscreen" },
  args: {
    authConfig: { mode: "local", oidc_enabled: false },
    username: "",
    password: "",
    onUsernameChange: fn(),
    onPasswordChange: fn(),
    onSubmit: fn((e) => e.preventDefault()),
    loading: false,
    error: null,
  },
} satisfies Meta<typeof SentinelLoginScreen>;
export default meta;

type Story = StoryObj<typeof meta>;

export const LocalMode: Story = {
  render: (args) => (
    <ControlledLogin
      authConfig={args.authConfig}
      onSubmit={args.onSubmit}
      loading={args.loading}
      error={args.error}
    />
  ),
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement);
    await userEvent.type(canvas.getByLabelText("Username"), "secops-admin");
    await userEvent.type(canvas.getByLabelText("Password"), "hunter2-sentinel");
    await userEvent.click(canvas.getByRole("button", { name: "Sign in" }));
    await expect(args.onSubmit).toHaveBeenCalledTimes(1);
  },
};

export const SsoMode: Story = {
  args: {
    authConfig: { mode: "sso", oidc_enabled: true },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      canvas.getByRole("link", { name: "Sign in with SSO" }),
    ).toBeInTheDocument();
  },
};

export const HybridMode: Story = {
  render: (args) => (
    <ControlledLogin
      authConfig={{ mode: "hybrid", oidc_enabled: true }}
      onSubmit={args.onSubmit}
      loading={args.loading}
      error={args.error}
    />
  ),
};

export const LoadingConfig: Story = {
  args: {
    authConfig: null,
    error: null,
  },
};

export const AuthError: Story = {
  args: {
    authConfig: { mode: "local", oidc_enabled: false },
    error: "Invalid credentials. Verify your username and password.",
  },
};
