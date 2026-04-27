import client from "./client";
import type { Annotation, AnnotationType, AnnotationPayload } from "../types";

export const getAnnotations = (symbolId: number): Promise<Annotation[]> =>
  client.get(`/annotations/${symbolId}`).then((r) => r.data);

export const createAnnotation = (
  symbolId: number,
  type: AnnotationType,
  payload: AnnotationPayload
): Promise<Annotation> =>
  client.post(`/annotations/${symbolId}`, { type, payload }).then((r) => r.data);

export const updateAnnotation = (
  annotationId: number,
  type: AnnotationType,
  payload: AnnotationPayload
): Promise<Annotation> =>
  client.put(`/annotations/${annotationId}`, { type, payload }).then((r) => r.data);

export const deleteAnnotation = (annotationId: number): Promise<void> =>
  client.delete(`/annotations/${annotationId}`).then(() => undefined);
