"use client";

import {
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@calliopelabs/ui";
import { Building2Icon, CheckIcon, ChevronsUpDownIcon } from "lucide-react";
import * as React from "react";

export interface TenantMembershipOption {
  tenant_id: string;
  role: string;
  scoped_teams?: string[];
  scoped_projects?: string[];
  is_default?: boolean;
}

export interface TenantSwitcherProps {
  tenants: readonly TenantMembershipOption[];
  activeTenantId?: string | null;
  onSwitch?: (tenantId: string) => Promise<void> | void;
  switching?: boolean;
}

function formatRoleLabel(role: string): string {
  return role
    .replace(/^zentinelle_/, "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

/**
 * Unobtrusive multi-tenant switcher for the console header:
 * - 0 memberships: hidden
 * - 1 membership: compact single-tenant badge
 * - >=2 memberships: dropdown switcher with role labels and active indicator
 */
export function TenantSwitcher({
  tenants,
  activeTenantId,
  onSwitch,
  switching = false,
}: TenantSwitcherProps) {
  if (tenants.length === 0) return null;

  const active =
    tenants.find((t) => t.tenant_id === activeTenantId) ??
    tenants.find((t) => t.is_default) ??
    tenants[0];

  if (tenants.length === 1) {
    return (
      <span
        data-testid="tenant-badge"
        className="inline-flex max-w-48 items-center gap-1.5 rounded-md border border-border bg-muted/40 px-2.5 py-1 text-xs font-medium text-muted-foreground"
        title={`Active tenant: ${active.tenant_id} (${formatRoleLabel(active.role)})`}
      >
        <Building2Icon aria-hidden className="size-3.5 shrink-0" />
        <span className="truncate">{active.tenant_id}</span>
      </span>
    );
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={switching}
          aria-label={`Switch tenant (current: ${active.tenant_id})`}
          className="max-w-52 gap-1.5"
        >
          <Building2Icon aria-hidden className="size-3.5 shrink-0" />
          <span className="truncate">{active.tenant_id}</span>
          <ChevronsUpDownIcon
            aria-hidden
            className="size-3.5 shrink-0 opacity-60"
          />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-56">
        <DropdownMenuLabel>Switch tenant</DropdownMenuLabel>
        <DropdownMenuSeparator />
        {tenants.map((tenant) => {
          const isCurrent = tenant.tenant_id === active.tenant_id;
          return (
            <DropdownMenuItem
              key={tenant.tenant_id}
              disabled={switching || isCurrent}
              onSelect={() => {
                if (!isCurrent) void onSwitch?.(tenant.tenant_id);
              }}
              className="flex items-center justify-between gap-3"
            >
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">
                  {tenant.tenant_id}
                </p>
                <p className="truncate text-xs text-muted-foreground">
                  {formatRoleLabel(tenant.role)}
                </p>
              </div>
              {isCurrent && (
                <CheckIcon
                  aria-hidden
                  className="size-4 shrink-0 text-primary"
                />
              )}
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
