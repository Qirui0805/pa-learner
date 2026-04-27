import type { OHLCVBar } from "../types";

export interface TimeframeOption {
  value: string;
  label: string;
}

const PRESET_TIMEFRAMES = ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d", "1w", "1mo"];

const LABELS: Record<string, string> = {
  "1m": "1m",
  "3m": "3m",
  "5m": "5m",
  "15m": "15m",
  "30m": "30m",
  "1h": "1H",
  "2h": "2H",
  "4h": "4H",
  "1d": "1D",
  "1w": "1W",
  "1mo": "1M",
};

const INTERVAL_ALIASES: Record<string, string> = {
  daily: "1d",
  weekly: "1w",
  monthly: "1mo",
  "1wk": "1w",
  "1week": "1w",
  "1weeks": "1w",
  "1hr": "1h",
  "1hour": "1h",
  "1hours": "1h",
  "60m": "1h",
  "1mon": "1mo",
  "1month": "1mo",
  "1months": "1mo",
};

export function normalizeTimeframe(interval: string): string {
  const raw = interval.trim();
  if (/^\d+M$/.test(raw)) {
    return `${raw.slice(0, -1)}mo`;
  }

  const lower = raw.toLowerCase();
  if (INTERVAL_ALIASES[lower]) {
    return INTERVAL_ALIASES[lower];
  }

  const minuteMatch = lower.match(/^(\d+)(m|min|mins|minute|minutes)$/);
  if (minuteMatch) return `${minuteMatch[1]}m`;

  const hourMatch = lower.match(/^(\d+)(h|hr|hrs|hour|hours)$/);
  if (hourMatch) return `${hourMatch[1]}h`;

  const dayMatch = lower.match(/^(\d+)(d|day|days)$/);
  if (dayMatch) return `${dayMatch[1]}d`;

  const weekMatch = lower.match(/^(\d+)(w|wk|wks|week|weeks)$/);
  if (weekMatch) return `${weekMatch[1]}w`;

  const monthMatch = lower.match(/^(\d+)(mo|mon|mons|month|months)$/);
  if (monthMatch) return `${monthMatch[1]}mo`;

  return lower;
}

export function intervalToSeconds(interval: string): number | null {
  const normalized = normalizeTimeframe(interval);
  const match = normalized.match(/^(\d+)(m|h|d|w|mo)$/);
  if (!match) return null;

  const value = Number(match[1]);
  const unit = match[2];
  if (unit === "m") return value * 60;
  if (unit === "h") return value * 60 * 60;
  if (unit === "d") return value * 24 * 60 * 60;
  if (unit === "w") return value * 7 * 24 * 60 * 60;
  return value * 30 * 24 * 60 * 60;
}

export function formatTimeframeLabel(interval: string): string {
  const normalized = normalizeTimeframe(interval);
  return LABELS[normalized] ?? normalized.toUpperCase();
}

export function getTimeframeOptions(baseInterval: string): TimeframeOption[] {
  const normalizedBase = normalizeTimeframe(baseInterval);
  const baseSeconds = intervalToSeconds(normalizedBase);

  const options = new Set<string>([normalizedBase]);
  if (baseSeconds !== null) {
    PRESET_TIMEFRAMES.forEach((candidate) => {
      const candidateSeconds = intervalToSeconds(candidate);
      if (candidateSeconds !== null && candidateSeconds >= baseSeconds) {
        options.add(candidate);
      }
    });
  }

  return Array.from(options)
    .sort((left, right) => (intervalToSeconds(left) ?? 0) - (intervalToSeconds(right) ?? 0))
    .map((value) => ({ value, label: formatTimeframeLabel(value) }));
}

function getBucketStart(time: number, timeframe: string): number {
  const normalized = normalizeTimeframe(timeframe);
  const fixedInterval = normalized.match(/^(\d+)(m|h|d)$/);
  if (fixedInterval) {
    const seconds = intervalToSeconds(normalized)!;
    return Math.floor(time / seconds) * seconds;
  }

  const weekMatch = normalized.match(/^(\d+)w$/);
  if (weekMatch) {
    const weeks = Number(weekMatch[1]);
    const date = new Date(time * 1000);
    const midnight = Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate()) / 1000;
    const dayOfWeek = date.getUTCDay();
    const daysSinceMonday = (dayOfWeek + 6) % 7;
    const weekStart = midnight - daysSinceMonday * 24 * 60 * 60;
    const anchor = Date.UTC(1970, 0, 5) / 1000;
    const span = weeks * 7 * 24 * 60 * 60;
    return anchor + Math.floor((weekStart - anchor) / span) * span;
  }

  const monthMatch = normalized.match(/^(\d+)mo$/);
  if (monthMatch) {
    const months = Number(monthMatch[1]);
    const date = new Date(time * 1000);
    const totalMonths = date.getUTCFullYear() * 12 + date.getUTCMonth();
    const bucketMonths = Math.floor(totalMonths / months) * months;
    const year = Math.floor(bucketMonths / 12);
    const month = bucketMonths % 12;
    return Date.UTC(year, month, 1) / 1000;
  }

  return time;
}

export function resampleOHLCV(data: OHLCVBar[], timeframe: string): OHLCVBar[] {
  const normalized = normalizeTimeframe(timeframe);
  if (data.length === 0) return data;

  const buckets = new Map<number, OHLCVBar>();

  data.forEach((bar) => {
    const bucketStart = getBucketStart(bar.time, normalized);
    const existing = buckets.get(bucketStart);

    if (!existing) {
      buckets.set(bucketStart, { ...bar, time: bucketStart });
      return;
    }

    existing.high = Math.max(existing.high, bar.high);
    existing.low = Math.min(existing.low, bar.low);
    existing.close = bar.close;
    existing.volume += bar.volume;
  });

  return Array.from(buckets.values()).sort((left, right) => left.time - right.time);
}
