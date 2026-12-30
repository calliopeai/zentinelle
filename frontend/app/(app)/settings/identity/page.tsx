"use client";

import { useCapabilities } from "@/components/PermissionGuard";
import { IdentitySettingsConnected } from "@/ui/screens/settings/connected";

export default function IdentitySettingsPage() {
  return <IdentitySettingsConnected capabilities={useCapabilities()} />;
}
