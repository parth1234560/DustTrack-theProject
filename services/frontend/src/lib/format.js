export function formatDate(value) {
  if (!value) return "—";
  try {
    return new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
  } catch {
    return value;
  }
}

export const FINAL_STATUSES = new Set(["COMPLETED", "FAILED"]);
export const SEVERITIES = ["LOW", "MEDIUM", "HIGH"];
export const STATUSES = ["PENDING", "PROCESSING", "COMPLETED", "FAILED"];
export const DUST_RATING_LABELS = ["0 – Clean", "1 – Light", "2 – Moderate", "3 – Heavy"];

export function titleCase(value) {
  return value ? value.charAt(0).toUpperCase() + value.slice(1).toLowerCase() : "";
}
