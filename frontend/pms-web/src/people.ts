/** Two initials for an avatar: "Dr. Asha Rao" -> "AR". */
export function initials(name: string): string {
  const parts = name.replace(/^Dr\.?\s+/i, "").split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase() || "?";
}

/** "34 years" (or "8 months" for a baby) from a yyyy-mm-dd date of birth. */
export function ageOf(dateOfBirth: string): string {
  const born = new Date(`${dateOfBirth}T00:00:00`);
  const now = new Date();
  let months = (now.getFullYear() - born.getFullYear()) * 12 + (now.getMonth() - born.getMonth());
  if (now.getDate() < born.getDate()) months -= 1;
  if (months < 24) return `${Math.max(months, 0)} month${months === 1 ? "" : "s"}`;
  const years = Math.floor(months / 12);
  return `${years} years`;
}
