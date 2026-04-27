import { useEffect } from "react";
import { getAnnotations } from "../api/annotationApi";
import { useChartStore } from "../store/chartStore";

export function useAnnotations(symbolId: number | null) {
  const setAnnotations = useChartStore((s) => s.setAnnotations);

  useEffect(() => {
    if (symbolId === null) {
      setAnnotations([]);
      return;
    }
    getAnnotations(symbolId).then(setAnnotations).catch(console.error);
  }, [symbolId, setAnnotations]);
}
