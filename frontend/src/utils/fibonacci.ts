import type { FibLevelSetting } from "../types";

export const DEFAULT_FIB_LEVELS: FibLevelSetting[] = [
  { value: 0, enabled: true },
  { value: 0.236, enabled: false },
  { value: 0.382, enabled: false },
  { value: 0.5, enabled: false },
  { value: 0.618, enabled: false },
  { value: 0.786, enabled: false },
  { value: 1, enabled: true },
  { value: 1.618, enabled: false },
  { value: 2, enabled: true },
  { value: 3, enabled: true },
];

function normalizeFibLevel(value: number): number {
  return Math.round(value * 1000000) / 1000000;
}

export function parseFibLevelsInput(input: string): number[] | null {
  const parts = input
    .split(/[,\s]+/)
    .map((part) => part.trim())
    .filter(Boolean);

  if (parts.length === 0) {
    return null;
  }

  const levels: number[] = [];
  for (const part of parts) {
    const parsed = Number(part);
    if (!Number.isFinite(parsed)) {
      return null;
    }
    const normalized = normalizeFibLevel(parsed);
    if (!levels.includes(normalized)) {
      levels.push(normalized);
    }
  }

  return levels.length > 0 ? levels : null;
}

export function coerceFibLevels(value: unknown): number[] | null {
  if (!Array.isArray(value)) {
    return null;
  }

  const levels: number[] = [];
  for (const item of value) {
    const parsed = typeof item === "number" ? item : Number(item);
    if (!Number.isFinite(parsed)) {
      return null;
    }
    const normalized = normalizeFibLevel(parsed);
    if (!levels.includes(normalized)) {
      levels.push(normalized);
    }
  }

  return levels.length > 0 ? levels : null;
}

export function coerceFibLevelSettings(value: unknown): FibLevelSetting[] | null {
  if (!Array.isArray(value)) {
    return null;
  }

  const settings: FibLevelSetting[] = [];
  for (const item of value) {
    if (!item || typeof item !== "object") {
      return null;
    }
    const setting = item as { value?: unknown; enabled?: unknown };
    const parsedValue =
      typeof setting.value === "number" ? setting.value : Number(setting.value);
    if (!Number.isFinite(parsedValue)) {
      return null;
    }
    settings.push({
      value: normalizeFibLevel(parsedValue),
      enabled: setting.enabled !== false,
    });
  }

  return settings.length > 0 ? settings : null;
}

export function formatFibLevelsInput(levels: number[]): string {
  return levels.map(formatFibLevelLabel).join(", ");
}

export function formatFibLevelLabel(level: number): string {
  return normalizeFibLevel(level).toString();
}
