"use client";

import { ArrowRightIcon, ShieldCheckIcon } from "lucide-react";
import type { FormEvent } from "react";

export interface AuthConfig {
  mode: string;
  oidc_enabled: boolean;
}

export interface SentinelLoginScreenProps {
  authConfig: AuthConfig | null;
  username: string;
  password: string;
  onUsernameChange: (value: string) => void;
  onPasswordChange: (value: string) => void;
  onSubmit: (e: FormEvent) => void;
  loading: boolean;
  error: string | null;
  ssoHref?: string;
}

/**
 * Obsidian Sentinel authentication control-plane entrance.
 * Pure presentational component tested in Storybook first, then wired to
 * `/auth/config` discovery and session login in `app/(login)/auth/login/page.tsx`.
 */
export function SentinelLoginScreen({
  authConfig,
  username,
  password,
  onUsernameChange,
  onPasswordChange,
  onSubmit,
  loading,
  error,
  ssoHref = "/api/zentinelle/v1/auth/oidc/login",
}: SentinelLoginScreenProps) {
  return (
    <main className="sentinel-grid-bg relative flex min-h-screen w-full items-center justify-center overflow-hidden bg-[#060911] px-4 py-12 text-slate-100">
      {/* Ambient cyan & indigo radial aura */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            "radial-gradient(620px 380px at 50% 24%, rgba(34, 211, 238, 0.14), transparent 70%), radial-gradient(520px 320px at 20% 80%, rgba(99, 102, 241, 0.10), transparent 70%)",
        }}
      />

      <div className="relative z-10 w-full max-w-md space-y-6">
        {/* Sentinel emblem & display lockup */}
        <div className="flex flex-col items-center gap-3 text-center">
          <div className="flex size-14 items-center justify-center rounded-xl border border-cyan-400/30 bg-cyan-400/10 shadow-[0_0_28px_rgba(34,211,238,0.22)]">
            {/* eslint-disable-next-line @next/next/no-img-element -- static brand mark works in both Next.js and Storybook */}
            <img
              src="/logo-icon.svg"
              alt=""
              width={32}
              height={32}
              className="size-8"
            />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-center gap-2">
              <h1 className="font-head text-2xl font-semibold tracking-[0.14em] text-slate-50 uppercase">
                Zentinelle
              </h1>
              <span className="rounded border border-cyan-400/30 bg-cyan-400/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold tracking-[0.14em] text-cyan-300 uppercase">
                Sentinel
              </span>
            </div>
            <p className="font-mono text-[11px] tracking-[0.14em] text-slate-400 uppercase">
              AI Agent Governance · Runtime Policy · Telemetry
            </p>
          </div>
        </div>

        {/* Elevated obsidian auth card */}
        <section
          aria-label="Sign in"
          className="relative overflow-hidden rounded-lg border border-cyan-400/20 bg-[#0c1220]/95 p-6 shadow-[inset_0_1px_0_rgba(255,255,255,0.05),0_20px_50px_rgba(2,6,23,0.7)] backdrop-blur-md"
        >
          {/* Top cyan hairline accent */}
          <div
            aria-hidden="true"
            className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-transparent via-cyan-400/80 to-transparent"
          />

          <div className="mb-5 space-y-1">
            <h2 className="font-head text-base font-semibold text-slate-100">
              Control Plane Access
            </h2>
            <p className="text-xs text-slate-400">
              Authenticate to manage agent policies, approvals, and live
              telemetry.
            </p>
          </div>

          <div className="space-y-4">
            {!authConfig && !error && (
              <p
                role="status"
                className="rounded-md border border-slate-700/70 bg-slate-900/60 px-3 py-2.5 font-mono text-xs text-slate-300"
              >
                Loading sign-in options…
              </p>
            )}

            {error && (
              <p
                role="alert"
                className="rounded-md border border-rose-500/35 bg-rose-500/10 px-3 py-2.5 text-sm text-rose-200"
              >
                {error}
              </p>
            )}

            {authConfig?.oidc_enabled && (
              <a
                href={ssoHref}
                className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-[#22d3ee] px-4 text-sm font-semibold text-[#041019] transition-colors hover:bg-[#38dcf4] focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#0c1220] focus-visible:outline-none"
              >
                <span>Sign in with SSO</span>
                <ArrowRightIcon aria-hidden="true" className="size-4" />
              </a>
            )}

            {authConfig?.mode === "sso" && !authConfig.oidc_enabled && (
              <p
                role="alert"
                className="rounded-md border border-amber-500/35 bg-amber-500/10 px-3 py-2.5 text-sm text-amber-200"
              >
                Single sign-on is not configured. Contact your administrator.
              </p>
            )}

            {authConfig?.oidc_enabled && authConfig.mode !== "sso" && (
              <div className="relative flex items-center py-1">
                <div className="grow border-t border-slate-700/60" />
                <span className="mx-3 shrink-0 font-mono text-[10px] tracking-[0.14em] text-slate-400 uppercase">
                  or local operator
                </span>
                <div className="grow border-t border-slate-700/60" />
              </div>
            )}

            {authConfig && authConfig.mode !== "sso" && (
              <form onSubmit={onSubmit} className="space-y-4">
                <div className="space-y-1.5">
                  <label
                    htmlFor="username"
                    className="block font-mono text-[11px] font-medium tracking-[0.1em] text-slate-300 uppercase"
                  >
                    Username
                  </label>
                  <input
                    id="username"
                    type="text"
                    autoComplete="username"
                    required
                    value={username}
                    onChange={(e) => onUsernameChange(e.target.value)}
                    className="flex h-10 w-full rounded-lg border border-slate-700/80 bg-[#060911] px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus-visible:border-cyan-400/60 focus-visible:ring-2 focus-visible:ring-cyan-400/40 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50"
                    placeholder="Enter your username"
                  />
                </div>

                <div className="space-y-1.5">
                  <label
                    htmlFor="password"
                    className="block font-mono text-[11px] font-medium tracking-[0.1em] text-slate-300 uppercase"
                  >
                    Password
                  </label>
                  <input
                    id="password"
                    type="password"
                    autoComplete="current-password"
                    required
                    value={password}
                    onChange={(e) => onPasswordChange(e.target.value)}
                    className="flex h-10 w-full rounded-lg border border-slate-700/80 bg-[#060911] px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus-visible:border-cyan-400/60 focus-visible:ring-2 focus-visible:ring-cyan-400/40 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50"
                    placeholder="Enter your password"
                  />
                </div>

                <button
                  type="submit"
                  disabled={loading}
                  className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-[#22d3ee] px-4 py-2 text-sm font-semibold text-[#041019] transition-colors hover:bg-[#38dcf4] focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#0c1220] focus-visible:outline-none disabled:pointer-events-none disabled:opacity-50"
                >
                  <span>{loading ? "Signing in..." : "Sign in"}</span>
                  {!loading && (
                    <ArrowRightIcon aria-hidden="true" className="size-4" />
                  )}
                </button>
              </form>
            )}
          </div>

          {/* Posture footer strip */}
          <div className="mt-6 flex items-center justify-between border-t border-slate-800/80 pt-3.5 font-mono text-[10px] tracking-[0.12em] text-slate-400 uppercase">
            <span className="inline-flex items-center gap-1.5 text-emerald-400">
              <span
                aria-hidden="true"
                className="animate-sentinel-posture size-1.5 rounded-full bg-emerald-400"
              />
              Policy Engine Enforcing
            </span>
            <span className="inline-flex items-center gap-1">
              <ShieldCheckIcon
                aria-hidden="true"
                className="size-3 text-cyan-400"
              />
              Zero-Trust GRC
            </span>
          </div>
        </section>
      </div>
    </main>
  );
}
