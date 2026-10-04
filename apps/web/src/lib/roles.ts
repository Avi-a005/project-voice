import type { Role } from "./api/client";

export const ROLES: Role[] = ["viewer", "member", "admin", "owner"];

const RANK: Record<Role, number> = { viewer: 0, member: 1, admin: 2, owner: 3 };

export function atLeast(role: Role, minimum: Role): boolean {
  return RANK[role] >= RANK[minimum];
}

export const ROLE_DESCRIPTIONS: Record<Role, string> = {
  viewer: "Read-only access",
  member: "Build and test agents",
  admin: "Manage members and API keys",
  owner: "Full control, including deletion",
};
