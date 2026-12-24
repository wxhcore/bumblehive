import type { SVGProps } from "react";

const paths = {
  wrench: "M21 6.5a6 6 0 0 1-7.5 7.4l-7 7a2.4 2.4 0 0 1-3.4-3.4l7-7A6 6 0 0 1 17.5 3l-4 4 3.5 3.5Z",
  chevron: "m6 9 6 6 6-6",
  refresh: "M20 11a8 8 0 1 0-2 6M20 4v7h-7",
  puzzle: "M4 5h4a3 3 0 1 1 6 0h4a1 1 0 0 1 1 1v4a3 3 0 1 1 0 6v4a1 1 0 0 1-1 1h-4a3 3 0 0 0-6 0H4a1 1 0 0 1-1-1v-4a3 3 0 1 0 0-6V6a1 1 0 0 1 1-1Z",
  upload: "M12 15V3m-5 5 5-5 5 5M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5",
  plus: "M12 5v14M5 12h14",
  lock: "M7 10V7a5 5 0 0 1 10 0v3M6 10h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2Z",
  trash: "M3 6h18M9 6V3h6v3M5 6l1 14a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1l1-14M10 10v7m4-7v7",
  archive: "M14 2H5a1 1 0 0 0-1 1v18a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V8Zm0 0v6h6M9 2v2h2v2H9v2h2v2H9v2h2v2H9v3h3v-3h-1",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 6.8V12l3.4 2",
  filter: "M3 6h18M6 12h12M10 18h4",
  warning: "M10.3 4.1a2 2 0 0 1 3.4 0l8.1 14A2 2 0 0 1 20.1 21H3.9a2 2 0 0 1-1.7-2.9Z M12 9v5m0 3h.01",
  home: "m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z",
  search: "m21 21-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0",
  settings: "m9 3 1-1h4l1 3 3 2 3 1v4l-3 1-2 3-1 3h-4l-1-3-3-2-3-1V9l3-1 2-3ZM15 11a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  panel: "M9 3v18M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1",
  newChat: "M21.5 11.5c0 4.8-4.2 8.5-9.5 8.5-1.5 0-2.9-.3-4.2-.8L3 21l1.3-4.3a8 8 0 0 1-1.8-5.2C2.5 6.8 6.7 3 12 3s9.5 3.8 9.5 8.5ZM12 8.5v6m-3-3h6",
  project: "M2 8V6a2 2 0 0 1 2-2h5l2.5 3H20a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8Zm0 0h10",
  folderPlus: "M2 8V6a2 2 0 0 1 2-2h5l2.5 3H20a2 2 0 0 1 2 2v3M2 8h10M2 8v10a2 2 0 0 0 2 2h10m5-5v7m-3.5-3.5h7",
  more: "M5 12h.1M12 12h.1M19 12h.1",
  folder: "M3 7V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1ZM3 10h18",
  close: "m6 6 12 12M6 18 18 6",
} as const;

export function Icon({ name, ...props }: SVGProps<SVGSVGElement> & { name: keyof typeof paths }) {
  return <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}><path d={paths[name]} /></svg>;
}
