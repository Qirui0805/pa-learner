import { useEffect, useMemo, useState } from "react";
import { getOHLCV } from "../api/dataApi";
import type { OHLCVBar, TimeWindowFilter } from "../types";
import { dateToUnixEnd, dateToUnixStart } from "../utils/chartFilters";
import { normalizeTimeframe, resampleOHLCV } from "../utils/timeframe";

export function useOHLCV(
  symbolId: number | null,
  timeframe: string | null,
  baseInterval?: string | null,
  startDate?: string | null,
  endDate?: string | null,
  timeWindowFilter?: TimeWindowFilter
) {
  const [rawData, setRawData] = useState<OHLCVBar[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (symbolId === null) {
      setRawData([]);
      return;
    }
    setLoading(true);
    setError(null);
    getOHLCV(symbolId, {
      start: dateToUnixStart(startDate),
      end: dateToUnixEnd(endDate),
      timeWindowStart: timeWindowFilter?.enabled ? timeWindowFilter.startTime : undefined,
      timeWindowEnd: timeWindowFilter?.enabled ? timeWindowFilter.endTime : undefined,
    })
      .then(setRawData)
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, [
    endDate,
    startDate,
    symbolId,
    timeWindowFilter?.enabled,
    timeWindowFilter?.endTime,
    timeWindowFilter?.startTime,
  ]);

  const data = useMemo(() => {
    if (!timeframe || rawData.length === 0) return rawData;

    const normalizedSelected = normalizeTimeframe(timeframe);
    const normalizedBase = baseInterval ? normalizeTimeframe(baseInterval) : null;

    if (normalizedBase === normalizedSelected) {
      return rawData;
    }

    return resampleOHLCV(rawData, normalizedSelected);
  }, [baseInterval, rawData, timeframe]);

  return { data, loading, error };
}
