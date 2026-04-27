import { Toolbar } from "./Toolbar";
import { ChartContainer } from "./ChartContainer";
import { useChartStore } from "../../store/chartStore";

export function ChartPage() {
  const activeSymbol = useChartStore((s) => s.activeSymbol);
  const selectedTimeframe = useChartStore((s) => s.selectedTimeframe);
  const dateRange = useChartStore((s) => s.dateRange);
  const viewRangePreset = useChartStore((s) => s.viewRangePreset);
  const timeWindowFilter = useChartStore((s) => s.timeWindowFilter);

  return (
    <div className="flex flex-col h-full min-h-0">
      <Toolbar />
      <div className="flex-1 min-h-0">
        <ChartContainer
          symbolId={activeSymbol?.id ?? null}
          baseInterval={activeSymbol?.interval ?? null}
          timeframe={selectedTimeframe}
          startDate={dateRange.startDate}
          endDate={dateRange.endDate}
          viewRangePreset={viewRangePreset}
          timeWindowFilter={timeWindowFilter}
          enableReplay
        />
      </div>
    </div>
  );
}
