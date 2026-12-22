import { createContext, useContext, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { deliveryUrl, openFile } from "../../api/deliveries";
import { collectDeliveries, fileInfo, fullPath, type Delivery } from "../../lib/deliveries";
import { isMacDesktop, isWindowsDesktop } from "../../lib/platform";
import type { AssistantIteration } from "../../types/api";
import { FilePreview, PreviewPane } from "./FilePreview";

const desktop = isMacDesktop || isWindowsDesktop;
interface DeliveryActions {
  preview: (file: Delivery) => void;
  open: (file: Delivery, action: "open" | "reveal" | "copy") => void;
}
const Actions = createContext<DeliveryActions | null>(null);

export function DeliveryLayout({ children, sessionId, workspace, notify }: {
  children: ReactNode;
  sessionId: string | null;
  workspace: string | null;
  notify: (message: string) => void;
}) {
  const [selection, select] = useState<{ sessionId: string; file: Delivery; revision: number } | null>(null);
  useEffect(() => { select(null); }, [sessionId]);
  const actions = useMemo<DeliveryActions | null>(() => sessionId ? {
    // A card refers to the current file. Clicking it again should retry or refresh it.
    preview: file => select(previous => ({ sessionId, file, revision: (previous?.revision ?? 0) + 1 })),
    async open(file, action) {
      try {
        if (action === "copy") {
          await navigator.clipboard.writeText(fullPath(workspace, file.path));
          notify("已复制文件路径");
        } else {
          await openFile(deliveryUrl(sessionId, file), action);
        }
      } catch (error) {
        notify(error instanceof Error ? error.message : "文件操作失败");
      }
    },
  } : null, [notify, sessionId, workspace]);

  const file = selection?.sessionId === sessionId ? selection.file : null;
  const url = file && sessionId ? deliveryUrl(sessionId, file) : null;
  return (
    <div className="delivery-layout">
      <Actions.Provider value={actions}>{children}</Actions.Provider>
      {file && url && actions && (
        <PreviewPane>
          <FilePreview key={selection?.revision} file={file} url={url} onClose={() => select(null)}
            onOpen={desktop ? () => actions.open(file, "open") : undefined} />
        </PreviewPane>
      )}
    </div>
  );
}

export function DeliveryCards({ iterations }: { iterations: AssistantIteration[] }) {
  const actions = useContext(Actions);
  if (!actions) return null;
  const files = collectDeliveries(iterations);
  if (!files.length) return null;
  return (
    <div className="delivery-list" aria-label="交付文件">
      {files.map(file => <FileRow key={file.path} file={file} actions={actions} />)}
    </div>
  );
}

function FileRow({ file, actions }: { file: Delivery; actions: DeliveryActions }) {
  const id = useId();
  const menu = useRef<HTMLDivElement>(null);
  const { name, format, size } = fileInfo(file);
  return (
    <div className="delivery-row">
      <button className="delivery-file" title={file.description || file.path}
        onClick={() => actions.preview(file)}>
        <strong>{name}</strong>
        <span>{format ?? "文件"} · {size}</span>
      </button>
      {desktop && format && <button className="file-open" onClick={() => actions.open(file, "open")}>打开</button>}
      <button className="file-more" aria-label={`${name} 的更多操作`} popoverTarget={id}
        onClick={event => {
          if (!menu.current) return;
          const rect = event.currentTarget.getBoundingClientRect();
          menu.current.style.right = window.innerWidth - rect.right + "px";
          menu.current.style.top = (rect.bottom + 100 > window.innerHeight ? rect.top - 90 : rect.bottom + 4) + "px";
        }}>···</button>
      <div ref={menu} id={id} popover="auto" className="delivery-menu" onClick={() => menu.current?.hidePopover()}>
        {desktop && <button onClick={() => actions.open(file, "reveal")}>在文件夹中显示</button>}
        <button onClick={() => actions.open(file, "copy")}>复制路径</button>
      </div>
    </div>
  );
}
