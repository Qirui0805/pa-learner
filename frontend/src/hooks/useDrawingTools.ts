import { useCallback, useEffect, useRef, useState } from "react";
import type { IChartApi, IPriceLine, ISeriesApi, SeriesType } from "lightweight-charts";
import { useChartStore } from "../store/chartStore";
import {
  createAnnotation,
  deleteAnnotation,
  getAnnotations,
  updateAnnotation as persistAnnotationUpdate,
} from "../api/annotationApi";
import type { Annotation, AnnotationPayload, AnnotationType } from "../types";
import { coerceFibLevels, formatFibLevelLabel } from "../utils/fibonacci";

interface DrawPoint {
  time: number;
  price: number;
  x: number;
  y: number;
}

interface PixelPoint {
  x: number;
  y: number;
}

interface PriceLineEntry {
  line: IPriceLine;
  annotationId: number;
}

interface DragInteraction {
  annotation: Annotation;
  pointerId: number;
  originalPayload: DrawingPayloadRecord;
  startPointer: PixelPoint;
  buildPayload: (
    start: PixelPoint,
    current: PixelPoint
  ) => DrawingPayloadRecord | null;
}

type DrawingPayloadRecord = Record<string, unknown>;

const TWO_POINT_TOOLS: AnnotationType[] = ["trendline", "fibonacci", "rectangle"];
const MIN_TWO_POINT_DISTANCE_PX = 8;
const HANDLE_SIZE_PX = 10;
const ACTION_BUTTON_HEIGHT_PX = 18;
const TEXT_ANCHOR_OFFSET_X = 4;
const HLINE_HANDLE_OFFSET_X = 48;
const RANGE_LABEL_WIDTH_PX = 140;

function normalizeChartTime(timeValue: unknown): number | null {
  if (typeof timeValue === "number" && Number.isFinite(timeValue)) {
    return timeValue;
  }

  if (typeof timeValue === "string") {
    const parsedDate = Date.parse(timeValue);
    if (!Number.isNaN(parsedDate)) {
      return Math.floor(parsedDate / 1000);
    }
    const parsedNumber = Number(timeValue);
    return Number.isFinite(parsedNumber) ? parsedNumber : null;
  }

  if (
    timeValue &&
    typeof timeValue === "object" &&
    "year" in timeValue &&
    "month" in timeValue &&
    "day" in timeValue
  ) {
    const businessDay = timeValue as { year: number; month: number; day: number };
    return Math.floor(Date.UTC(businessDay.year, businessDay.month - 1, businessDay.day) / 1000);
  }

  return null;
}

function coerceNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === "string") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function asPayloadRecord(payload: AnnotationPayload): DrawingPayloadRecord {
  return payload && typeof payload === "object" ? (payload as DrawingPayloadRecord) : {};
}

function clonePayload(payload: DrawingPayloadRecord): DrawingPayloadRecord {
  return structuredClone(payload);
}

function payloadsEqual(
  firstPayload: DrawingPayloadRecord,
  secondPayload: DrawingPayloadRecord
): boolean {
  return JSON.stringify(firstPayload) === JSON.stringify(secondPayload);
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

function formatPriceValue(value: number): string {
  const absoluteValue = Math.abs(value);
  const maximumFractionDigits =
    absoluteValue >= 1000 ? 2 : absoluteValue >= 100 ? 3 : absoluteValue >= 1 ? 4 : 6;

  return value.toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits,
  });
}

function formatPriceDifferenceLabel(startPrice: number, endPrice: number): string {
  const difference = endPrice - startPrice;
  const sign = difference > 0 ? "+" : "";
  return `Δ ${sign}${formatPriceValue(difference)}`;
}

export function useDrawingTools(
  chart: IChartApi | null,
  mainSeries: ISeriesApi<SeriesType> | null,
  symbolId: number | null,
  svgRef: React.RefObject<SVGSVGElement | null>,
  containerRef: React.RefObject<HTMLDivElement | null>,
  deleteLayerRef: React.RefObject<HTMLDivElement | null>
) {
  const {
    activeDrawingTool,
    annotations,
    fibLevels,
    showDrawings,
    addAnnotation,
    removeAnnotation,
    setAnnotations,
    setDrawingTool,
    updateAnnotation: updateStoredAnnotation,
  } = useChartStore();

  const [selectedAnnotationId, setSelectedAnnotationId] = useState<number | null>(null);

  const firstPointRef = useRef<DrawPoint | null>(null);
  const hoverPointRef = useRef<DrawPoint | null>(null);
  const priceLineMapRef = useRef<Map<number, PriceLineEntry>>(new Map());
  const draftPayloadRef = useRef<Map<number, DrawingPayloadRecord>>(new Map());
  const interactionRef = useRef<DragInteraction | null>(null);
  const dragCleanupRef = useRef<(() => void) | null>(null);
  const renderSVGRef = useRef<() => void>(() => undefined);

  const refreshAnnotations = useCallback(() => {
    if (symbolId === null) {
      return Promise.resolve();
    }
    return getAnnotations(symbolId).then(setAnnotations).catch(console.error);
  }, [setAnnotations, symbolId]);

  const getEnabledFibLevels = useCallback(
    (payload: DrawingPayloadRecord) =>
      coerceFibLevels(payload.levels) ??
      fibLevels.filter((level) => level.enabled).map((level) => level.value),
    [fibLevels]
  );

  const toPixel = useCallback(
    (time: number, price: number): PixelPoint | null => {
      if (!chart || !mainSeries) {
        return null;
      }
      const x = chart.timeScale().timeToCoordinate(
        time as Parameters<typeof chart.timeScale>["length"] extends 0 ? never : number
      );
      const y = mainSeries.priceToCoordinate(price);
      if (x === null || y === null) {
        return null;
      }
      return { x, y };
    },
    [chart, mainSeries]
  );

  const toChartPoint = useCallback(
    (x: number, y: number): DrawPoint | null => {
      if (!chart || !mainSeries || !containerRef.current) {
        return null;
      }
      const bounds = containerRef.current.getBoundingClientRect();
      const nextX = clamp(x, 0, bounds.width);
      const nextY = clamp(y, 0, bounds.height);
      const time = normalizeChartTime(chart.timeScale().coordinateToTime(nextX));
      const price = mainSeries.coordinateToPrice(nextY);
      if (time === null || price === null) {
        return null;
      }
      return { time, price, x: nextX, y: nextY };
    },
    [chart, containerRef, mainSeries]
  );

  const getLocalPointerPosition = useCallback(
    (event: PointerEvent): PixelPoint | null => {
      const container = containerRef.current;
      if (!container) {
        return null;
      }
      const bounds = container.getBoundingClientRect();
      return {
        x: clamp(event.clientX - bounds.left, 0, bounds.width),
        y: clamp(event.clientY - bounds.top, 0, bounds.height),
      };
    },
    [containerRef]
  );

  const cancelActiveInteraction = useCallback((clearDraft: boolean) => {
    const interaction = interactionRef.current;
    if (dragCleanupRef.current) {
      dragCleanupRef.current();
      dragCleanupRef.current = null;
    }
    interactionRef.current = null;
    if (clearDraft && interaction) {
      draftPayloadRef.current.delete(interaction.annotation.id);
      renderSVGRef.current();
    }
  }, []);

  const commitAnnotationPayload = useCallback(
    (annotation: Annotation, nextPayload: DrawingPayloadRecord) => {
      draftPayloadRef.current.delete(annotation.id);
      updateStoredAnnotation({ ...annotation, payload: nextPayload });
      renderSVGRef.current();

      persistAnnotationUpdate(annotation.id, annotation.type, nextPayload)
        .then((updatedAnnotation) => {
          updateStoredAnnotation(updatedAnnotation);
        })
        .catch((error) => {
          console.error(error);
          refreshAnnotations().catch(console.error);
        });
    },
    [refreshAnnotations, updateStoredAnnotation]
  );

  const promptTextUpdate = useCallback(
    (annotation: Annotation, payload: DrawingPayloadRecord) => {
      const currentText = typeof payload.text === "string" ? payload.text : "";
      const nextText = window.prompt("Edit label text:", currentText);
      if (nextText === null) {
        return;
      }
      const trimmed = nextText.trim();
      if (!trimmed) {
        return;
      }
      commitAnnotationPayload(annotation, { ...payload, text: trimmed });
    },
    [commitAnnotationPayload]
  );

  const startPointerInteraction = useCallback(
    (
      annotation: Annotation,
      event: PointerEvent,
      originalPayload: DrawingPayloadRecord,
      buildPayload: (
        start: PixelPoint,
        current: PixelPoint
      ) => DrawingPayloadRecord | null
    ) => {
      if (activeDrawingTool !== "cursor" || event.button !== 0) {
        return;
      }

      const startPointer = getLocalPointerPosition(event);
      if (!startPointer) {
        return;
      }

      cancelActiveInteraction(false);
      event.preventDefault();
      event.stopPropagation();
      setSelectedAnnotationId(annotation.id);

      const interaction: DragInteraction = {
        annotation,
        pointerId: event.pointerId,
        originalPayload: clonePayload(originalPayload),
        startPointer,
        buildPayload,
      };

      const applyPreview = (point: PixelPoint | null) => {
        if (!point) {
          return;
        }
        const nextPayload = interaction.buildPayload(interaction.startPointer, point);
        if (!nextPayload) {
          return;
        }
        draftPayloadRef.current.set(annotation.id, nextPayload);
        renderSVGRef.current();
      };

      const finishInteraction = (point: PixelPoint | null) => {
        const currentInteraction = interactionRef.current;
        if (!currentInteraction || currentInteraction.pointerId !== interaction.pointerId) {
          return;
        }

        const nextPayload =
          point !== null
            ? currentInteraction.buildPayload(currentInteraction.startPointer, point)
            : draftPayloadRef.current.get(annotation.id) ?? currentInteraction.originalPayload;

        if (dragCleanupRef.current) {
          dragCleanupRef.current();
          dragCleanupRef.current = null;
        }
        interactionRef.current = null;
        draftPayloadRef.current.delete(annotation.id);

        if (!nextPayload || payloadsEqual(currentInteraction.originalPayload, nextPayload)) {
          renderSVGRef.current();
          return;
        }

        commitAnnotationPayload(currentInteraction.annotation, nextPayload);
      };

      const handlePointerMove = (moveEvent: PointerEvent) => {
        if (moveEvent.pointerId !== interaction.pointerId) {
          return;
        }
        applyPreview(getLocalPointerPosition(moveEvent));
      };

      const handlePointerUp = (upEvent: PointerEvent) => {
        if (upEvent.pointerId !== interaction.pointerId) {
          return;
        }
        upEvent.preventDefault();
        finishInteraction(getLocalPointerPosition(upEvent));
      };

      const handlePointerCancel = (cancelEvent: PointerEvent) => {
        if (cancelEvent.pointerId !== interaction.pointerId) {
          return;
        }
        finishInteraction(getLocalPointerPosition(cancelEvent));
      };

      dragCleanupRef.current = () => {
        window.removeEventListener("pointermove", handlePointerMove);
        window.removeEventListener("pointerup", handlePointerUp);
        window.removeEventListener("pointercancel", handlePointerCancel);
      };

      interactionRef.current = interaction;
      window.addEventListener("pointermove", handlePointerMove);
      window.addEventListener("pointerup", handlePointerUp);
      window.addEventListener("pointercancel", handlePointerCancel);
    },
    [activeDrawingTool, cancelActiveInteraction, commitAnnotationPayload, getLocalPointerPosition]
  );

  function appendHtmlLine(
    layer: HTMLDivElement,
    p1: PixelPoint,
    p2: PixelPoint,
    color: string,
    dashed: boolean
  ) {
    const line = document.createElement("div");
    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const length = Math.hypot(dx, dy);
    const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
    line.style.position = "absolute";
    line.style.left = `${p1.x}px`;
    line.style.top = `${p1.y}px`;
    line.style.width = `${length}px`;
    line.style.height = "0";
    line.style.borderTop = `2px ${dashed ? "dashed" : "solid"} ${color}`;
    line.style.transformOrigin = "0 0";
    line.style.transform = `rotate(${angle}deg)`;
    line.style.pointerEvents = "none";
    line.style.zIndex = "20";
    layer.appendChild(line);
  }

  function appendHtmlRect(
    layer: HTMLDivElement,
    p1: PixelPoint,
    p2: PixelPoint,
    color: string,
    dashed: boolean,
    selected: boolean
  ) {
    const rect = document.createElement("div");
    rect.style.position = "absolute";
    rect.style.left = `${Math.min(p1.x, p2.x)}px`;
    rect.style.top = `${Math.min(p1.y, p2.y)}px`;
    rect.style.width = `${Math.abs(p2.x - p1.x)}px`;
    rect.style.height = `${Math.abs(p2.y - p1.y)}px`;
    rect.style.border = `1px ${dashed ? "dashed" : "solid"} ${color}`;
    rect.style.background = dashed
      ? "rgba(251,191,36,0.08)"
      : selected
        ? "rgba(253,224,71,0.12)"
        : "rgba(245,158,11,0.1)";
    rect.style.pointerEvents = "none";
    rect.style.zIndex = "20";
    layer.appendChild(rect);
  }

  function appendHtmlFibLevel(
    layer: HTMLDivElement,
    p1: PixelPoint,
    p2: PixelPoint,
    labelText: string,
    dashed: boolean
  ) {
    const line = document.createElement("div");
    line.style.position = "absolute";
    line.style.left = `${Math.min(p1.x, p2.x)}px`;
    line.style.top = `${p1.y}px`;
    line.style.width = `${Math.abs(p2.x - p1.x)}px`;
    line.style.height = "0";
    line.style.borderTop = `1px ${dashed ? "dashed" : "solid"} ${dashed ? "#fbbf24" : "#94a3b8"}`;
    line.style.pointerEvents = "none";
    line.style.zIndex = "20";
    layer.appendChild(line);

    const label = document.createElement("div");
    label.textContent = labelText;
    label.style.position = "absolute";
    label.style.left = `${p2.x + 4}px`;
    label.style.top = `${p1.y - 8}px`;
    label.style.fontSize = "10px";
    label.style.color = dashed ? "#fbbf24" : "#94a3b8";
    label.style.pointerEvents = "none";
    label.style.zIndex = "20";
    layer.appendChild(label);
  }

  function appendHtmlText(
    layer: HTMLDivElement,
    p: PixelPoint,
    text: string,
    color: string,
    fontSize: number,
    selected: boolean,
    interactive: boolean,
    onPointerDown?: (event: PointerEvent) => void,
    onDoubleClick?: (event: MouseEvent) => void
  ) {
    const label = document.createElement("div");
    label.textContent = text;
    label.style.position = "absolute";
    label.style.left = `${p.x + TEXT_ANCHOR_OFFSET_X}px`;
    label.style.top = `${p.y - fontSize}px`;
    label.style.fontSize = `${fontSize}px`;
    label.style.color = color;
    label.style.pointerEvents = interactive ? "auto" : "none";
    label.style.cursor = interactive ? "move" : "default";
    label.style.zIndex = "20";
    label.style.userSelect = "none";
    label.style.padding = "2px 4px";
    label.style.borderRadius = "4px";
    if (selected) {
      label.style.background = "rgba(15,23,42,0.85)";
      label.style.outline = "1px solid #fbbf24";
      label.style.boxShadow = "0 0 0 1px rgba(251,191,36,0.15)";
    }
    if (onPointerDown) {
      label.addEventListener("pointerdown", onPointerDown);
    }
    if (onDoubleClick) {
      label.addEventListener("dblclick", onDoubleClick);
    }
    layer.appendChild(label);
    return label;
  }

  function appendHtmlPoint(layer: HTMLDivElement, p: PixelPoint) {
    const point = document.createElement("div");
    point.style.position = "absolute";
    point.style.left = `${p.x - 4}px`;
    point.style.top = `${p.y - 4}px`;
    point.style.width = "8px";
    point.style.height = "8px";
    point.style.borderRadius = "9999px";
    point.style.background = "#f59e0b";
    point.style.border = "1px solid #fef3c7";
    point.style.pointerEvents = "none";
    point.style.zIndex = "20";
    layer.appendChild(point);
  }

  function appendActionButton(
    layer: HTMLDivElement,
    centerX: number,
    centerY: number,
    label: string,
    onClick: () => void
  ) {
    const width = label.length > 1 ? 36 : 18;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.style.position = "absolute";
    button.style.left = `${centerX - width / 2}px`;
    button.style.top = `${centerY - ACTION_BUTTON_HEIGHT_PX / 2}px`;
    button.style.width = `${width}px`;
    button.style.height = `${ACTION_BUTTON_HEIGHT_PX}px`;
    button.style.borderRadius = "9999px";
    button.style.border = "1px solid #64748b";
    button.style.background = "#0f172a";
    button.style.color = label === "x" ? "#f87171" : "#fbbf24";
    button.style.fontSize = label.length > 1 ? "10px" : "11px";
    button.style.lineHeight = `${ACTION_BUTTON_HEIGHT_PX - 2}px`;
    button.style.cursor = "pointer";
    button.style.pointerEvents = "auto";
    button.style.display = "flex";
    button.style.alignItems = "center";
    button.style.justifyContent = "center";
    button.style.padding = "0";
    button.style.userSelect = "none";
    button.style.zIndex = "40";
    button.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      event.stopPropagation();
    });
    button.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      onClick();
    });
    layer.appendChild(button);
  }

  function appendRangeInfoLabel(
    layer: HTMLDivElement,
    x: number,
    y: number,
    labelText: string,
    accentColor: string
  ) {
    const label = document.createElement("div");
    label.textContent = labelText;
    label.style.position = "absolute";
    label.style.left = `${x}px`;
    label.style.top = `${y}px`;
    label.style.padding = "3px 8px";
    label.style.borderRadius = "9999px";
    label.style.border = `1px solid ${accentColor}`;
    label.style.background = "rgba(15,23,42,0.92)";
    label.style.color = accentColor;
    label.style.fontSize = "11px";
    label.style.fontWeight = "600";
    label.style.lineHeight = "1.2";
    label.style.whiteSpace = "nowrap";
    label.style.pointerEvents = "none";
    label.style.userSelect = "none";
    label.style.zIndex = "33";
    layer.appendChild(label);
  }

  function appendDragHandle(
    layer: HTMLDivElement,
    point: PixelPoint,
    cursor: string,
    onPointerDown: (event: PointerEvent) => void
  ) {
    const handle = document.createElement("div");
    handle.style.position = "absolute";
    handle.style.left = `${point.x - HANDLE_SIZE_PX / 2}px`;
    handle.style.top = `${point.y - HANDLE_SIZE_PX / 2}px`;
    handle.style.width = `${HANDLE_SIZE_PX}px`;
    handle.style.height = `${HANDLE_SIZE_PX}px`;
    handle.style.borderRadius = "9999px";
    handle.style.border = "2px solid #fde68a";
    handle.style.background = "#1e293b";
    handle.style.boxShadow = "0 0 0 2px rgba(15,23,42,0.35)";
    handle.style.cursor = cursor;
    handle.style.pointerEvents = "auto";
    handle.style.touchAction = "none";
    handle.style.zIndex = "35";
    handle.addEventListener("pointerdown", onPointerDown);
    layer.appendChild(handle);
  }

  function appendLineHitArea(
    layer: HTMLDivElement,
    p1: PixelPoint,
    p2: PixelPoint,
    cursor: string,
    onPointerDown: (event: PointerEvent) => void
  ) {
    const hitArea = document.createElement("div");
    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const length = Math.max(Math.hypot(dx, dy), 18);
    const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
    hitArea.style.position = "absolute";
    hitArea.style.left = `${p1.x}px`;
    hitArea.style.top = `${p1.y - 6}px`;
    hitArea.style.width = `${length}px`;
    hitArea.style.height = "12px";
    hitArea.style.background = "transparent";
    hitArea.style.transformOrigin = "0 6px";
    hitArea.style.transform = `rotate(${angle}deg)`;
    hitArea.style.cursor = cursor;
    hitArea.style.pointerEvents = "auto";
    hitArea.style.touchAction = "none";
    hitArea.style.zIndex = "30";
    hitArea.addEventListener("pointerdown", onPointerDown);
    layer.appendChild(hitArea);
  }

  function appendRectHitArea(
    layer: HTMLDivElement,
    p1: PixelPoint,
    p2: PixelPoint,
    cursor: string,
    onPointerDown: (event: PointerEvent) => void
  ) {
    const hitArea = document.createElement("div");
    hitArea.style.position = "absolute";
    hitArea.style.left = `${Math.min(p1.x, p2.x)}px`;
    hitArea.style.top = `${Math.min(p1.y, p2.y)}px`;
    hitArea.style.width = `${Math.max(Math.abs(p2.x - p1.x), 12)}px`;
    hitArea.style.height = `${Math.max(Math.abs(p2.y - p1.y), 12)}px`;
    hitArea.style.background = "transparent";
    hitArea.style.cursor = cursor;
    hitArea.style.pointerEvents = "auto";
    hitArea.style.touchAction = "none";
    hitArea.style.zIndex = "30";
    hitArea.addEventListener("pointerdown", onPointerDown);
    layer.appendChild(hitArea);
  }

  function appendFullWidthHitArea(
    layer: HTMLDivElement,
    width: number,
    y: number,
    cursor: string,
    onPointerDown: (event: PointerEvent) => void
  ) {
    const hitArea = document.createElement("div");
    hitArea.style.position = "absolute";
    hitArea.style.left = "0";
    hitArea.style.top = `${y - 6}px`;
    hitArea.style.width = `${width}px`;
    hitArea.style.height = "12px";
    hitArea.style.background = "transparent";
    hitArea.style.cursor = cursor;
    hitArea.style.pointerEvents = "auto";
    hitArea.style.touchAction = "none";
    hitArea.style.zIndex = "25";
    hitArea.addEventListener("pointerdown", onPointerDown);
    layer.appendChild(hitArea);
  }

  function appendSelectedHLine(layer: HTMLDivElement, width: number, y: number) {
    const line = document.createElement("div");
    line.style.position = "absolute";
    line.style.left = "0";
    line.style.top = `${y}px`;
    line.style.width = `${width}px`;
    line.style.height = "0";
    line.style.borderTop = "1px dashed rgba(253,224,71,0.85)";
    line.style.pointerEvents = "none";
    line.style.zIndex = "22";
    layer.appendChild(line);
  }

  async function handleDeleteAnnotation(annotationId: number) {
    const entry = priceLineMapRef.current.get(annotationId);
    if (entry && mainSeries) {
      try {
        mainSeries.removePriceLine(entry.line);
      } catch {
        // Ignore stale price-line handles while deleting annotations.
      }
      priceLineMapRef.current.delete(annotationId);
    }

    if (selectedAnnotationId === annotationId) {
      setSelectedAnnotationId(null);
    }

    draftPayloadRef.current.delete(annotationId);
    removeAnnotation(annotationId);
    await deleteAnnotation(annotationId).catch(console.error);
  }

  const renderSVG = useCallback(() => {
    const svg = svgRef.current;
    const container = containerRef.current;
    const deleteLayer = deleteLayerRef.current;
    if (!svg || !container || !deleteLayer || !chart || !mainSeries) {
      return;
    }

    const { width, height } = container.getBoundingClientRect();
    svg.setAttribute("width", String(width));
    svg.setAttribute("height", String(height));
    deleteLayer.style.width = `${width}px`;
    deleteLayer.style.height = `${height}px`;

    while (svg.firstChild) {
      svg.removeChild(svg.firstChild);
    }
    while (deleteLayer.firstChild) {
      deleteLayer.removeChild(deleteLayer.firstChild);
    }

    if (!showDrawings) {
      for (const [annotationId, entry] of priceLineMapRef.current.entries()) {
        try {
          mainSeries.removePriceLine(entry.line);
        } catch {
          // Ignore stale price-line handles while hiding drawings.
        }
        priceLineMapRef.current.delete(annotationId);
      }
      return;
    }

    const isCursorMode = activeDrawingTool === "cursor";

    for (const annotation of annotations) {
      const payload = draftPayloadRef.current.get(annotation.id) ?? asPayloadRecord(annotation.payload);
      const selected = isCursorMode && selectedAnnotationId === annotation.id;

      if (annotation.type === "hline") {
        const price = coerceNumber(payload.price);
        if (price === null) {
          continue;
        }

        const y = mainSeries.priceToCoordinate(price);
        if (y === null) {
          continue;
        }

        if (isCursorMode) {
          appendFullWidthHitArea(deleteLayer, width, y, "ns-resize", (event) => {
            startPointerInteraction(annotation, event, payload, (start, current) => {
              const nextY = current.y - (start.y - y);
              const nextPrice = mainSeries.coordinateToPrice(clamp(nextY, 0, height));
              return nextPrice === null ? null : { ...payload, price: nextPrice };
            });
          });
        }

        if (selected) {
          appendSelectedHLine(deleteLayer, width, y);
          appendDragHandle(deleteLayer, { x: Math.max(24, width - HLINE_HANDLE_OFFSET_X), y }, "ns-resize", (event) => {
            startPointerInteraction(annotation, event, payload, (start, current) => {
              const nextY = current.y - (start.y - y);
              const nextPrice = mainSeries.coordinateToPrice(clamp(nextY, 0, height));
              return nextPrice === null ? null : { ...payload, price: nextPrice };
            });
          });
          appendActionButton(deleteLayer, width - 16, y - 14, "x", () => {
            handleDeleteAnnotation(annotation.id).catch(console.error);
          });
        }

        continue;
      }

      if (annotation.type === "trendline" || annotation.type === "rectangle") {
        const p1Time = coerceNumber(payload.p1_time);
        const p1Price = coerceNumber(payload.p1_price);
        const p2Time = coerceNumber(payload.p2_time);
        const p2Price = coerceNumber(payload.p2_price);
        if (p1Time === null || p1Price === null || p2Time === null || p2Price === null) {
          continue;
        }

        const p1 = toPixel(p1Time, p1Price);
        const p2 = toPixel(p2Time, p2Price);
        if (!p1 || !p2) {
          continue;
        }

        const color = typeof payload.color === "string" ? payload.color : "#f59e0b";
        const displayColor = selected ? "#fde68a" : color;

        if (annotation.type === "trendline") {
          appendHtmlLine(deleteLayer, p1, p2, displayColor, false);
        } else {
          appendHtmlRect(deleteLayer, p1, p2, displayColor, false, selected);
          const rectanglePriceDifference = formatPriceDifferenceLabel(p1Price, p2Price);
          const rectangleAccentColor =
            p2Price > p1Price ? "#22c55e" : p2Price < p1Price ? "#f87171" : "#fbbf24";
          appendRangeInfoLabel(
            deleteLayer,
            clamp(Math.min(p1.x, p2.x) + 8, 8, Math.max(8, width - RANGE_LABEL_WIDTH_PX)),
            clamp(Math.min(p1.y, p2.y) - 24, 8, Math.max(8, height - 24)),
            rectanglePriceDifference,
            rectangleAccentColor
          );
        }

        if (isCursorMode) {
          const startMove = (event: PointerEvent) => {
            startPointerInteraction(annotation, event, payload, (start, current) => {
              const deltaX = current.x - start.x;
              const deltaY = current.y - start.y;
              const nextP1 = toChartPoint(p1.x + deltaX, p1.y + deltaY);
              const nextP2 = toChartPoint(p2.x + deltaX, p2.y + deltaY);
              if (!nextP1 || !nextP2) {
                return null;
              }
              return {
                ...payload,
                p1_time: nextP1.time,
                p1_price: nextP1.price,
                p2_time: nextP2.time,
                p2_price: nextP2.price,
              };
            });
          };

          if (annotation.type === "trendline") {
            appendLineHitArea(deleteLayer, p1, p2, "move", startMove);
          } else {
            appendRectHitArea(deleteLayer, p1, p2, "move", startMove);
          }
        }

        if (selected) {
          appendDragHandle(deleteLayer, p1, "grab", (event) => {
            startPointerInteraction(annotation, event, payload, (_start, current) => {
              const nextP1 = toChartPoint(current.x, current.y);
              if (!nextP1) {
                return null;
              }
              return {
                ...payload,
                p1_time: nextP1.time,
                p1_price: nextP1.price,
              };
            });
          });
          appendDragHandle(deleteLayer, p2, "grab", (event) => {
            startPointerInteraction(annotation, event, payload, (_start, current) => {
              const nextP2 = toChartPoint(current.x, current.y);
              if (!nextP2) {
                return null;
              }
              return {
                ...payload,
                p2_time: nextP2.time,
                p2_price: nextP2.price,
              };
            });
          });
          appendActionButton(deleteLayer, (p1.x + p2.x) / 2, Math.min(p1.y, p2.y) - 14, "x", () => {
            handleDeleteAnnotation(annotation.id).catch(console.error);
          });
        }

        continue;
      }

      if (annotation.type === "fibonacci") {
        const p1Time = coerceNumber(payload.p1_time);
        const p1Price = coerceNumber(payload.p1_price);
        const p2Time = coerceNumber(payload.p2_time);
        const p2Price = coerceNumber(payload.p2_price);
        if (p1Time === null || p1Price === null || p2Time === null || p2Price === null) {
          continue;
        }

        const p1 = toPixel(p1Time, p1Price);
        const p2 = toPixel(p2Time, p2Price);
        if (!p1 || !p2) {
          continue;
        }

        if (selected) {
          appendHtmlRect(deleteLayer, p1, p2, "rgba(253,224,71,0.4)", true, false);
        }

        const levels = getEnabledFibLevels(payload);
        const priceDiff = p2Price - p1Price;
        for (const level of levels) {
          const fibPrice = p2Price - level * priceDiff;
          const left = toPixel(p1Time, fibPrice);
          const right = toPixel(p2Time, fibPrice);
          if (!left || !right) {
            continue;
          }
          appendHtmlFibLevel(deleteLayer, left, right, formatFibLevelLabel(level), false);
        }

        const fibPriceDifference = formatPriceDifferenceLabel(p1Price, p2Price);
        const fibAccentColor =
          p2Price > p1Price ? "#22c55e" : p2Price < p1Price ? "#f87171" : "#fbbf24";
        appendRangeInfoLabel(
          deleteLayer,
          clamp(Math.min(p1.x, p2.x) + 8, 8, Math.max(8, width - RANGE_LABEL_WIDTH_PX)),
          clamp(Math.min(p1.y, p2.y) - 24, 8, Math.max(8, height - 24)),
          fibPriceDifference,
          fibAccentColor
        );

        if (isCursorMode) {
          appendRectHitArea(deleteLayer, p1, p2, "move", (event) => {
            startPointerInteraction(annotation, event, payload, (start, current) => {
              const deltaX = current.x - start.x;
              const deltaY = current.y - start.y;
              const nextP1 = toChartPoint(p1.x + deltaX, p1.y + deltaY);
              const nextP2 = toChartPoint(p2.x + deltaX, p2.y + deltaY);
              if (!nextP1 || !nextP2) {
                return null;
              }
              return {
                ...payload,
                p1_time: nextP1.time,
                p1_price: nextP1.price,
                p2_time: nextP2.time,
                p2_price: nextP2.price,
              };
            });
          });
        }

        if (selected) {
          appendDragHandle(deleteLayer, p1, "grab", (event) => {
            startPointerInteraction(annotation, event, payload, (_start, current) => {
              const nextP1 = toChartPoint(current.x, current.y);
              if (!nextP1) {
                return null;
              }
              return {
                ...payload,
                p1_time: nextP1.time,
                p1_price: nextP1.price,
              };
            });
          });
          appendDragHandle(deleteLayer, p2, "grab", (event) => {
            startPointerInteraction(annotation, event, payload, (_start, current) => {
              const nextP2 = toChartPoint(current.x, current.y);
              if (!nextP2) {
                return null;
              }
              return {
                ...payload,
                p2_time: nextP2.time,
                p2_price: nextP2.price,
              };
            });
          });
          appendActionButton(
            deleteLayer,
            Math.max(p1.x, p2.x),
            Math.min(p1.y, p2.y) - 14,
            "x",
            () => {
              handleDeleteAnnotation(annotation.id).catch(console.error);
            }
          );
        }

        continue;
      }

      if (annotation.type === "text") {
        const time = coerceNumber(payload.time);
        const price = coerceNumber(payload.price);
        if (time === null || price === null) {
          continue;
        }

        const point = toPixel(time, price);
        if (!point) {
          continue;
        }

        const text = typeof payload.text === "string" ? payload.text : "";
        const color = typeof payload.color === "string" ? payload.color : "#f8fafc";
        const fontSize = coerceNumber(payload.fontSize) ?? 12;

        const label = appendHtmlText(
          deleteLayer,
          point,
          text,
          color,
          fontSize,
          selected,
          isCursorMode,
          isCursorMode
            ? (event) => {
                startPointerInteraction(annotation, event, payload, (start, current) => {
                  const nextPoint = toChartPoint(
                    current.x - (start.x - point.x),
                    current.y - (start.y - point.y)
                  );
                  if (!nextPoint) {
                    return null;
                  }
                  return {
                    ...payload,
                    time: nextPoint.time,
                    price: nextPoint.price,
                  };
                });
              }
            : undefined,
          isCursorMode
            ? (event) => {
                event.preventDefault();
                event.stopPropagation();
                setSelectedAnnotationId(annotation.id);
                promptTextUpdate(annotation, payload);
              }
            : undefined
        );

        if (selected) {
          const labelWidth = label.offsetWidth || Math.max(48, text.length * fontSize * 0.65);
          const labelTop = point.y - fontSize;
          appendDragHandle(deleteLayer, point, "move", (event) => {
            startPointerInteraction(annotation, event, payload, (start, current) => {
              const nextPoint = toChartPoint(
                current.x - (start.x - point.x),
                current.y - (start.y - point.y)
              );
              if (!nextPoint) {
                return null;
              }
              return {
                ...payload,
                time: nextPoint.time,
                price: nextPoint.price,
              };
            });
          });
          appendActionButton(
            deleteLayer,
            clamp(point.x + labelWidth + 12, 18, width - 18),
            clamp(labelTop - 12, 12, height - 12),
            "Edit",
            () => {
              promptTextUpdate(annotation, payload);
            }
          );
          appendActionButton(
            deleteLayer,
            clamp(point.x - 12, 9, width - 9),
            clamp(labelTop - 12, 12, height - 12),
            "x",
            () => {
              handleDeleteAnnotation(annotation.id).catch(console.error);
            }
          );
        }
      }
    }

    if (firstPointRef.current && TWO_POINT_TOOLS.includes(activeDrawingTool as AnnotationType)) {
      const previewPoint = toPixel(firstPointRef.current.time, firstPointRef.current.price);
      if (previewPoint) {
        appendHtmlPoint(deleteLayer, previewPoint);
      }

      if (hoverPointRef.current) {
        const start = toPixel(firstPointRef.current.time, firstPointRef.current.price);
        const end = toPixel(hoverPointRef.current.time, hoverPointRef.current.price);
        if (start && end) {
          if (activeDrawingTool === "trendline") {
            appendHtmlLine(deleteLayer, start, end, "#fbbf24", true);
          } else if (activeDrawingTool === "rectangle") {
            appendHtmlRect(deleteLayer, start, end, "#fbbf24", true, false);
          } else if (activeDrawingTool === "fibonacci") {
            const previewLevels = fibLevels
              .filter((level) => level.enabled)
              .map((level) => level.value);
            const priceDiff = hoverPointRef.current.price - firstPointRef.current.price;
            for (const level of previewLevels) {
              const fibPrice = hoverPointRef.current.price - level * priceDiff;
              const left = toPixel(firstPointRef.current.time, fibPrice);
              const right = toPixel(hoverPointRef.current.time, fibPrice);
              if (!left || !right) {
                continue;
              }
              appendHtmlFibLevel(deleteLayer, left, right, formatFibLevelLabel(level), true);
            }
          }
        }
      }
    }
  }, [
    activeDrawingTool,
    annotations,
    chart,
    containerRef,
    deleteLayerRef,
    fibLevels,
    getEnabledFibLevels,
    mainSeries,
    promptTextUpdate,
    showDrawings,
    selectedAnnotationId,
    startPointerInteraction,
    svgRef,
    toChartPoint,
    toPixel,
  ]);

  useEffect(() => {
    renderSVGRef.current = renderSVG;
  }, [renderSVG]);

  useEffect(() => {
    return () => {
      cancelActiveInteraction(false);
    };
  }, [cancelActiveInteraction]);

  useEffect(() => {
    if (showDrawings) {
      return;
    }

    cancelActiveInteraction(true);
    firstPointRef.current = null;
    hoverPointRef.current = null;
    draftPayloadRef.current.clear();
    if (selectedAnnotationId !== null) {
      setSelectedAnnotationId(null);
    }
    renderSVGRef.current();
  }, [cancelActiveInteraction, selectedAnnotationId, showDrawings]);

  useEffect(() => {
    if (selectedAnnotationId !== null && !annotations.some((annotation) => annotation.id === selectedAnnotationId)) {
      setSelectedAnnotationId(null);
    }
  }, [annotations, selectedAnnotationId]);

  useEffect(() => {
    if (activeDrawingTool === "cursor") {
      return;
    }
    cancelActiveInteraction(false);
    draftPayloadRef.current.clear();
    if (selectedAnnotationId !== null) {
      setSelectedAnnotationId(null);
    }
    renderSVGRef.current();
  }, [activeDrawingTool, cancelActiveInteraction, selectedAnnotationId]);

  useEffect(() => {
    if (!mainSeries) {
      return;
    }

    const priceLineMap = priceLineMapRef.current;
    const annotationIds = new Set(annotations.map((annotation) => annotation.id));

    for (const [annotationId, entry] of priceLineMap.entries()) {
      if (!annotationIds.has(annotationId)) {
        try {
          mainSeries.removePriceLine(entry.line);
        } catch {
          // Ignore already-removed price lines while cleaning stale annotations.
        }
        priceLineMap.delete(annotationId);
      }
    }

    if (!showDrawings) {
      return;
    }

    for (const annotation of annotations) {
      if (annotation.type !== "hline") {
        continue;
      }

      const payload = draftPayloadRef.current.get(annotation.id) ?? asPayloadRecord(annotation.payload);
      const price = coerceNumber(payload.price);
      if (price === null) {
        continue;
      }

      const existing = priceLineMap.get(annotation.id);
      if (!existing) {
        const line = mainSeries.createPriceLine({
          price,
          color: typeof payload.color === "string" ? payload.color : "#f59e0b",
          lineWidth: selectedAnnotationId === annotation.id ? 2 : 1,
          lineStyle: 0,
          axisLabelVisible: true,
          title: "",
        });
        priceLineMap.set(annotation.id, { line, annotationId: annotation.id });
        continue;
      }

      existing.line.applyOptions({
        price,
        color: typeof payload.color === "string" ? payload.color : "#f59e0b",
        lineWidth: selectedAnnotationId === annotation.id ? 2 : 1,
      });
    }
  }, [annotations, mainSeries, selectedAnnotationId, showDrawings]);

  useEffect(() => {
    if (!chart) {
      return;
    }

    renderSVG();
    const handleTimeScaleChange = () => renderSVG();
    chart.timeScale().subscribeVisibleTimeRangeChange(handleTimeScaleChange);

    return () => {
      chart.timeScale().unsubscribeVisibleTimeRangeChange(handleTimeScaleChange);
    };
  }, [chart, renderSVG]);

  useEffect(() => {
    if (!chart || !mainSeries || !symbolId || !showDrawings) {
      return;
    }

    if (activeDrawingTool === "cursor") {
      firstPointRef.current = null;
      hoverPointRef.current = null;
      renderSVG();
      return;
    }

    const handleChartClick = (param: {
      time?: number | string;
      point?: { x: number; y: number };
    }) => {
      if (!param.time || !param.point) {
        return;
      }

      const price = mainSeries.coordinateToPrice(param.point.y);
      const time = normalizeChartTime(param.time);
      if (price === null || time === null) {
        return;
      }

      if (activeDrawingTool === "hline") {
        createAnnotation(symbolId, "hline", { price, color: "#f59e0b" })
          .then((annotation) => {
            addAnnotation(annotation);
            return refreshAnnotations();
          })
          .catch(console.error);
        setDrawingTool("cursor");
        return;
      }

      if (activeDrawingTool === "text") {
        const nextText = window.prompt("Enter label text:");
        if (!nextText) {
          return;
        }
        createAnnotation(symbolId, "text", {
          time,
          price,
          text: nextText,
          color: "#f8fafc",
          fontSize: 12,
        })
          .then((annotation) => {
            addAnnotation(annotation);
            return refreshAnnotations();
          })
          .catch(console.error);
        setDrawingTool("cursor");
        return;
      }

      if (TWO_POINT_TOOLS.includes(activeDrawingTool as AnnotationType)) {
        if (!firstPointRef.current) {
          firstPointRef.current = { time, price, x: param.point.x, y: param.point.y };
          hoverPointRef.current = null;
          renderSVG();
          return;
        }

        const firstPoint = firstPointRef.current;
        const deltaX = param.point.x - firstPoint.x;
        const deltaY = param.point.y - firstPoint.y;
        if (Math.hypot(deltaX, deltaY) < MIN_TWO_POINT_DISTANCE_PX) {
          return;
        }

        createAnnotation(symbolId, activeDrawingTool as AnnotationType, {
          p1_time: firstPoint.time,
          p1_price: firstPoint.price,
          p2_time: time,
          p2_price: price,
          color: "#f59e0b",
          levels:
            activeDrawingTool === "fibonacci"
              ? fibLevels.filter((level) => level.enabled).map((level) => level.value)
              : undefined,
        })
          .then((annotation) => {
            addAnnotation(annotation);
            return refreshAnnotations();
          })
          .catch(console.error);

        firstPointRef.current = null;
        hoverPointRef.current = null;
        renderSVG();
        setDrawingTool("cursor");
      }
    };

    chart.subscribeClick(handleChartClick as Parameters<typeof chart.subscribeClick>[0]);
    return () => {
      chart.unsubscribeClick(handleChartClick as Parameters<typeof chart.unsubscribeClick>[0]);
    };
  }, [
    activeDrawingTool,
    addAnnotation,
    chart,
    fibLevels,
    mainSeries,
    refreshAnnotations,
    renderSVG,
    setDrawingTool,
    showDrawings,
    symbolId,
  ]);

  useEffect(() => {
    if (
      !chart ||
      !mainSeries ||
      !showDrawings ||
      !TWO_POINT_TOOLS.includes(activeDrawingTool as AnnotationType)
    ) {
      return;
    }

    const handleCrosshairMove = (param: {
      time?: number | string;
      point?: { x: number; y: number };
    }) => {
      if (!firstPointRef.current) {
        return;
      }

      if (!param.time || !param.point) {
        hoverPointRef.current = null;
        renderSVG();
        return;
      }

      const price = mainSeries.coordinateToPrice(param.point.y);
      const time = normalizeChartTime(param.time);
      if (price === null || time === null) {
        hoverPointRef.current = null;
        renderSVG();
        return;
      }

      hoverPointRef.current = { time, price, x: param.point.x, y: param.point.y };
      renderSVG();
    };

    chart.subscribeCrosshairMove(handleCrosshairMove as Parameters<typeof chart.subscribeCrosshairMove>[0]);
    return () => {
      chart.unsubscribeCrosshairMove(
        handleCrosshairMove as Parameters<typeof chart.unsubscribeCrosshairMove>[0]
      );
    };
  }, [activeDrawingTool, chart, mainSeries, renderSVG, showDrawings]);

  return { renderSVG };
}
