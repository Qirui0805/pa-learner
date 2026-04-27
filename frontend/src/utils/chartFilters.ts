export function dateToUnixStart(date: string | null | undefined): number | undefined {
  if (!date) return undefined;
  const [year, month, day] = date.split("-").map(Number);
  return Math.floor(Date.UTC(year, month - 1, day) / 1000);
}

export function dateToUnixEnd(date: string | null | undefined): number | undefined {
  if (!date) return undefined;
  const [year, month, day] = date.split("-").map(Number);
  return Math.floor(Date.UTC(year, month - 1, day + 1) / 1000) - 1;
}
