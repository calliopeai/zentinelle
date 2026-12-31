"use client";

import { useLocale, useTranslations } from "next-intl";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import * as React from "react";

import { setLocale } from "@/app/actions/locale";
import { UiEnvironment } from "@/components/UiEnvironment";
import {
  AssistantDock,
  ZentinelleAssistantProvider,
} from "@/components/ZentinelleAssistant";
import { pickerLocales, type Locale } from "@/i18n/config";
import { authenticatedFetch } from "@/lib/auth/fetch";
import { logout, type SessionUser } from "@/lib/auth/session";
import { UNBUILT_ROUTES, capabilitiesForRole, interimTabs } from "@/ui/product";
import { useNavCopy } from "@/ui/shell/nav-copy";
import type { TenantMembershipOption } from "@/ui/shell/TenantSwitcher";
import { ZentinelleShell } from "@/ui/shell/ZentinelleShell";

const EMBED_KEY = "zentinelle:embed";
const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/zentinelle/v1";

/**
 * `?embed=1` (or an earlier page of this tab that had it) renders the page
 * with no chrome, so a marketing site can show the live tour. Kept in
 * sessionStorage so it survives navigations that drop the parameter.
 */
function embedNow(): boolean {
  return (
    new URLSearchParams(window.location.search).get("embed") === "1" ||
    sessionStorage.getItem(EMBED_KEY) === "1"
  );
}

const noSubscription = () => () => {};

function useEmbedMode(enabled: boolean): boolean {
  const pathname = usePathname();
  const embed = React.useSyncExternalStore(
    noSubscription,
    () => enabled && embedNow(),
    () => false,
  );
  React.useEffect(() => {
    if (embed) sessionStorage.setItem(EMBED_KEY, "1");
  }, [embed, pathname]);
  return embed;
}

/**
 * The (app) layout's client half: the Zentinelle shell around every page,
 * with the signed-in person, the language cookie and next/link wired in.
 */
export function ConsoleFrame({
  user,
  embeddable,
  children,
}: {
  user: SessionUser;
  /** Whether `?embed=1` may drop the chrome (the open-mode demo). */
  embeddable: boolean;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const locale = useLocale();
  const t = useTranslations("language");
  const navCopy = useNavCopy();
  const embed = useEmbedMode(embeddable);
  const capabilities = capabilitiesForRole(user.role, user.capabilities ?? []);
  const [tenants, setTenants] = React.useState<TenantMembershipOption[]>([]);
  const [activeTenantId, setActiveTenantId] = React.useState<string | null>(
    null,
  );
  const [switchingTenant, setSwitchingTenant] = React.useState(false);

  React.useEffect(() => {
    if (embed) return;
    let live = true;
    authenticatedFetch(`${API_URL}/identity/tenants`, {
      headers: { Accept: "application/json" },
    })
      .then((res) => (res.ok ? res.json() : null))
      .then(
        (
          data: {
            active_tenant_id?: string | null;
            tenants?: TenantMembershipOption[];
          } | null,
        ) => {
          if (!live || !data) return;
          setTenants(Array.isArray(data.tenants) ? data.tenants : []);
          setActiveTenantId(data.active_tenant_id ?? null);
        },
      )
      .catch(() => {
        // Gracefully ignore when identity/tenants is unavailable (e.g. open mode).
      });
    return () => {
      live = false;
    };
  }, [embed]);

  const handleTenantSwitch = React.useCallback(
    async (tenantId: string) => {
      setSwitchingTenant(true);
      try {
        const res = await authenticatedFetch(
          `${API_URL}/identity/tenants/switch`,
          {
            method: "POST",
            headers: {
              Accept: "application/json",
              "Content-Type": "application/json",
            },
            body: JSON.stringify({ tenant_id: tenantId }),
          },
        );
        if (res.ok) {
          const data = (await res.json().catch(() => ({}))) as {
            active_tenant_id?: string;
          };
          setActiveTenantId(data.active_tenant_id ?? tenantId);
          router.refresh();
        }
      } finally {
        setSwitchingTenant(false);
      }
    },
    [router],
  );

  if (embed) {
    return (
      <UiEnvironment link={Link}>
        <main className="min-h-dvh p-4">{children}</main>
      </UiEnvironment>
    );
  }

  return (
    <UiEnvironment link={Link}>
      <ZentinelleAssistantProvider>
        <ZentinelleShell
          pathname={pathname}
          capabilities={capabilities}
          user={{ name: user.username, email: user.email }}
          locale={locale}
          locales={pickerLocales.map((value) => ({ value, label: t(value) }))}
          onLocaleChange={async (next) => {
            await setLocale(next as Locale);
            router.refresh();
          }}
          onSignOut={async () => {
            try {
              await logout();
            } finally {
              window.location.href = "/auth/login";
            }
          }}
          onNavigate={(href) => router.push(href)}
          assistant={<AssistantDock />}
          defaultAssistantHidden
          hiddenRoutes={UNBUILT_ROUTES}
          tabs={interimTabs(pathname, capabilities, navCopy)}
          tenants={tenants}
          activeTenantId={activeTenantId}
          onTenantSwitch={handleTenantSwitch}
          switchingTenant={switchingTenant}
        >
          {children}
        </ZentinelleShell>
      </ZentinelleAssistantProvider>
    </UiEnvironment>
  );
}
