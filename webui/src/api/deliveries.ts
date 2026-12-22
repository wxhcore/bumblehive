import type { CSSProperties } from "react";
import type { Delivery } from "../lib/deliveries";
import { jsonInit, request, requestResponse } from "./http";

export interface WorkbookCell {
  text: string;
  style: CSSProperties;
  rowSpan?: number;
  colSpan?: number;
}

export interface Worksheet {
  name: string;
  rows: (WorkbookCell | null)[][];
  widths: number[];
  heights: number[];
  frozenRows: number;
  frozenColumns: number;
}

export type Preview =
  | { kind: "workbook"; sheets: Worksheet[] }
  | { kind: "pdf"; blob: Blob }
  | { kind: "text"; text: string }
  | { kind: "image"; blob: Blob };

export function deliveryUrl(sessionId: string, file: Delivery) {
  return `/api/v1/sessions/${encodeURIComponent(sessionId)}/deliveries/${encodeURIComponent(file.callId)}/${file.index}`;
}

export function openFile(url: string, action: "open" | "reveal") {
  return request(`${url}/open`, jsonInit("POST", { action }));
}

export async function previewFile(url: string, signal: AbortSignal): Promise<Preview> {
  const response = await requestResponse(`${url}/preview`, { signal });
  const type = response.headers.get("content-type") ?? "";
  if (type.startsWith("application/pdf")) return { kind: "pdf", blob: await response.blob() };
  if (type.includes("spreadsheetml.sheet")) {
    const data = await response.arrayBuffer();
    signal.throwIfAborted();
    return { kind: "workbook", sheets: await readSheets(data, signal) };
  }
  if (type.startsWith("image/")) return { kind: "image", blob: await response.blob() };
  return { kind: "text", text: await response.text() };
}

function readSheets(data: ArrayBuffer, signal: AbortSignal): Promise<Worksheet[]> {
  const worker = new Worker(new URL("../lib/workbook.worker.ts", import.meta.url), { type: "module" });
  const result = new Promise<Worksheet[]>((resolve, reject) => {
    signal.onabort = () => reject(signal.reason);
    worker.onerror = () => reject(new Error("无法读取表格，请打开原文件查看"));
    worker.onmessage = ({ data }) => data.error ? reject(new Error(data.error)) : resolve(data.sheets);
    worker.postMessage(data, [data]);
  });
  return result.finally(() => {
    signal.onabort = null;
    worker.terminate();
  });
}
