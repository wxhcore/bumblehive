import type { AssistantIteration, PresentedFile } from "../types/api";

export interface Delivery extends PresentedFile {
  callId: string;
  index: number;
}

export function collectDeliveries(iterations: AssistantIteration[]): Delivery[] {
  const byPath = new Map<string, Delivery>();
  for (const iteration of iterations) {
    for (const tool of iteration.tools ?? []) {
      if (tool.name !== "present" || tool.status !== "completed" || tool.detail?.kind !== "present") continue;
      tool.detail.files.forEach((file, index) => {
        byPath.set(file.path, { ...file, callId: tool.id, index });
      });
    }
  }
  return [...byPath.values()];
}

const formats = new Map([
  ["xlsx", "Excel"], ["pptx", "PowerPoint"], ["docx", "Word"], ["pdf", "PDF"],
  ["png", "PNG"], ["jpg", "JPEG"], ["jpeg", "JPEG"], ["webp", "WebP"],
  ["txt", "文本"], ["md", "Markdown"], ["csv", "CSV"],
]);

export function fileInfo(file: Delivery) {
  const name = file.path.split("/").at(-1) ?? file.path;
  const ext = name.slice(name.lastIndexOf(".") + 1).toLowerCase();
  const format = name.lastIndexOf(".") > 0 ? formats.get(ext) : undefined;
  const size = file.size < 1024 ? `${file.size} B`
    : file.size < 1024 ** 2 ? `${Math.round(file.size / 1024)} KB`
    : `${(file.size / 1024 ** 2).toFixed(1)} MB`;
  return { name, format, size };
}

export function fullPath(workspace: string | null, path: string): string {
  if (!workspace) return path;
  const separator = workspace.includes("\\") ? "\\" : "/";
  return workspace.replace(/[\\/]+$/, "") + separator + path.replaceAll("/", separator);
}
