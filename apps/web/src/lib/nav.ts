import {
  BarChart3,
  BookOpen,
  Bot,
  Cable,
  KeyRound,
  LayoutGrid,
  Megaphone,
  Phone,
  ScrollText,
  Settings2,
  Users,
  Webhook,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import type { Role } from "./api/client";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Minimum workspace role needed to open the page. */
  minRole: Role;
  keywords?: string[];
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

// Only features that exist are listed. New sections are added as phases ship.
export const NAV: NavGroup[] = [
  {
    label: "Workspace",
    items: [
      { href: "/", label: "Overview", icon: LayoutGrid, minRole: "viewer", keywords: ["home"] },
      {
        href: "/agents",
        label: "Agents",
        icon: Bot,
        minRole: "viewer",
        keywords: ["assistant", "bot", "prompt", "playground", "chat"],
      },
      {
        href: "/analytics",
        label: "Analytics",
        icon: BarChart3,
        minRole: "viewer",
        keywords: ["usage", "cost", "latency", "metrics", "reports", "dashboard", "billing"],
      },
      {
        href: "/phone",
        label: "Phone",
        icon: Phone,
        minRole: "viewer",
        keywords: ["telephony", "numbers", "calls", "twilio", "telnyx", "vonage", "inbound", "outbound"],
      },
      {
        href: "/campaigns",
        label: "Campaigns",
        icon: Megaphone,
        minRole: "viewer",
        keywords: ["outbound", "dialer", "contacts", "csv", "call list"],
      },
      {
        href: "/providers",
        label: "Providers",
        icon: Cable,
        minRole: "member",
        keywords: ["credentials", "llm", "stt", "tts", "openai", "voices", "models"],
      },
      {
        href: "/knowledge",
        label: "Knowledge",
        icon: BookOpen,
        minRole: "member",
        keywords: ["rag", "documents", "faq", "pdf", "search", "knowledge base"],
      },
      {
        href: "/tools",
        label: "Tools",
        icon: Wrench,
        minRole: "member",
        keywords: ["functions", "http", "api", "mcp", "integrations", "webhooks"],
      },
    ],
  },
  {
    label: "Settings",
    items: [
      { href: "/settings", label: "General", icon: Settings2, minRole: "viewer", keywords: ["rename", "delete"] },
      { href: "/settings/members", label: "Members", icon: Users, minRole: "viewer", keywords: ["team", "roles"] },
      { href: "/settings/api-keys", label: "API keys", icon: KeyRound, minRole: "admin", keywords: ["token", "credentials"] },
      {
        href: "/settings/webhooks",
        label: "Webhooks",
        icon: Webhook,
        minRole: "admin",
        keywords: ["events", "notifications", "callbacks", "integrations"],
      },
      { href: "/settings/audit-log", label: "Audit log", icon: ScrollText, minRole: "admin", keywords: ["security", "history"] },
    ],
  },
];

export const ALL_NAV_ITEMS: NavItem[] = NAV.flatMap((g) => g.items);
