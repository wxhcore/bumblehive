import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import { previewFile, type Preview, type Worksheet } from "../../api/deliveries";
import { ApiError } from "../../api/http";
import { fileInfo, type Delivery } from "../../lib/deliveries";
import { Icon } from "../Icon";
import { ZoomControls } from "./ZoomControls";

const PdfPreview = lazy(() => import("./PdfPreview"));

export function PreviewPane({ children }: { children: ReactNode }) {
  const pane = useRef<HTMLElement>(null);
  const [available, setAvailable] = useState(0);
  const [fraction, setFraction] = useState<number>();
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setAvailable(entry.contentRect.width));
    observer.observe(pane.current!.parentElement!);
    return () => observer.disconnect();
  }, []);

  const compact = available <= 800;
  const max = Math.max(0, available - (compact ? 16 : 360));
  const min = Math.min(300, max);
  const clamp = (value: number) => Math.round(Math.min(max, Math.max(min, value)));
  const initial = compact ? Math.min(440, available * 0.9) : available * 0.48;
  const width = clamp(fraction === undefined ? initial : available * fraction);
  const resize = (value: number) => setFraction(clamp(value) / available);

  return (
    <aside className="file-preview" aria-label="文件预览" ref={pane}
      style={{ width: available ? width : undefined }}>
      <div className="preview-resizer" role="separator" tabIndex={0} aria-orientation="vertical"
        aria-label="调整预览宽度" title="拖动调整预览宽度，双击恢复默认"
        aria-valuemin={min} aria-valuemax={max} aria-valuenow={width}
        onDoubleClick={() => setFraction(undefined)}
        onPointerDown={event => {
          if (event.button !== 0) return;
          event.preventDefault();
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={event => {
          if (event.currentTarget.hasPointerCapture(event.pointerId)) {
            resize(pane.current!.getBoundingClientRect().right - event.clientX);
          }
        }}
        onKeyDown={event => {
          const next = { ArrowLeft: width + 16, ArrowRight: width - 16, Home: min, End: max }[event.key];
          if (next === undefined) return;
          event.preventDefault();
          resize(next);
        }}
      />
      {children}
    </aside>
  );
}

interface PreviewProps {
  file: Delivery;
  url: string;
  onClose: () => void;
  onOpen?: () => void;
}

export function FilePreview({ file, url, onOpen, onClose }: PreviewProps) {
  const { name, format, size } = fileInfo(file);
  const [content, setContent] = useState<Preview>();
  const [error, setError] = useState("");
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    if (!format) return;
    const controller = new AbortController();
    previewFile(url, controller.signal).then(setContent, err => {
      if (controller.signal.aborted) return;
      setMissing(err instanceof ApiError && err.status === 404);
      setError(err.message || "无法预览此文件");
    });
    return () => controller.abort();
  }, [format, url]);

  return (
    <>
      <header>
        <strong title={file.path}>{name}</strong>
        {format && !missing && onOpen && <button className="file-open" onClick={onOpen}>打开</button>}
        <button onClick={onClose} aria-label="关闭预览"><Icon name="close" /></button>
      </header>
      {!format || error ? (
        <div className="file-status" role="status">
          <strong>{error || "此格式暂不支持预览"}</strong>
          <span>{file.path} · {size}</span>
          {missing && <span>恢复原文件后，重新点击文件卡片即可预览。</span>}
        </div>
      ) : content ? (
        <Suspense fallback={<div className="file-status">正在加载预览…</div>}>
          <PreviewContent content={content} name={name} onError={setError} />
        </Suspense>
      ) : <div className="file-status" role="status">正在加载预览…</div>}
    </>
  );
}

function PreviewContent({ content, name, onError }: {
  content: Preview;
  name: string;
  onError: (message: string) => void;
}) {
  switch (content.kind) {
    case "workbook": return <Workbook sheets={content.sheets} />;
    case "pdf": return <PdfPreview blob={content.blob} onError={onError} />;
    case "image": return <ImagePreview blob={content.blob} name={name} />;
    case "text": return <pre className="preview-text">{content.text}</pre>;
  }
}

function ImagePreview({ blob, name }: { blob: Blob; name: string }) {
  const image = useRef<HTMLImageElement>(null);
  const [failed, setFailed] = useState(false);
  const [ratio, setRatio] = useState(1);
  const [zoom, setZoom] = useState(100);
  const drag = useRef({ x: 0, y: 0 });
  useEffect(() => {
    const url = URL.createObjectURL(blob);
    if (image.current) image.current.src = url;
    return () => URL.revokeObjectURL(url);
  }, [blob]);
  if (failed) return <div className="file-status" role="status">无法加载图片，请检查原文件</div>;
  return (
    <>
      <div className="preview-image" data-zoomed={zoom > 100}
        onPointerDown={event => {
          if (zoom <= 100 || event.button !== 0 || event.pointerType !== "mouse") return;
          const area = event.currentTarget;
          area.setPointerCapture(event.pointerId);
          drag.current = { x: event.clientX + area.scrollLeft, y: event.clientY + area.scrollTop };
        }}
        onPointerMove={event => {
          const area = event.currentTarget;
          if (event.pointerType === "mouse" && area.hasPointerCapture(event.pointerId)) {
            area.scrollTo(drag.current.x - event.clientX, drag.current.y - event.clientY);
          }
        }}
      >
        <img ref={image} alt={name} draggable={false}
          style={{ width: `min(${zoom}cqw, ${zoom * ratio}cqh)` }}
          onLoad={({ currentTarget }) => setRatio(currentTarget.naturalWidth / currentTarget.naturalHeight)}
          onError={() => setFailed(true)} />
      </div>
      <footer className="preview-toolbar">
        <ZoomControls zoom={zoom} setZoom={setZoom} resetTitle="适应窗口" />
      </footer>
    </>
  );
}

function columnName(index: number) {
  let name = "";
  for (let i = index + 1; i > 0; i = Math.floor((i - 1) / 26)) {
    name = String.fromCharCode(65 + (i - 1) % 26) + name;
  }
  return name;
}

function frozenOffsets(sizes: number[], count: number, start: number) {
  return sizes.slice(0, count).map(size => {
    const offset = start;
    start += size;
    return offset;
  });
}

function Workbook({ sheets }: { sheets: Worksheet[] }) {
  const [active, setActive] = useState(0);
  const table = useRef<HTMLTableElement>(null);
  const sheet = sheets[active];
  const rowHeader = 46;
  const columnHeader = 26;
  const width = sheet.widths.reduce((a, b) => a + b, rowHeader);
  useEffect(() => {
    const element = table.current;
    if (!element) return;
    // Fit modest overflow without making wide sheets unreadable or re-rendering every cell.
    const observer = new ResizeObserver(([entry]) => {
      element.style.zoom = String(Math.min(1, Math.max(0.85, (entry.contentRect.width - 1) / width)));
    });
    observer.observe(element.parentElement!);
    return () => observer.disconnect();
  }, [sheet, width]);
  const top = frozenOffsets(sheet.heights, sheet.frozenRows, columnHeader);
  const left = frozenOffsets(sheet.widths, sheet.frozenColumns, rowHeader);
  return (
    <>
      <div className="preview-grid" key={active}>
        {!sheet.widths.length ? <div className="file-status">空白工作表</div> :
          <table ref={table} aria-label={sheet.name} style={{ width }}>
            <colgroup>
              <col style={{ width: rowHeader }} />
              {sheet.widths.map((width, i) => <col key={i} style={{ width }} />)}
            </colgroup>
            <thead><tr style={{ height: columnHeader }}><th />{sheet.widths.map((_, i) =>
              <th key={i} scope="col" style={{ left: left[i] }}>{columnName(i)}</th>)}</tr></thead>
            <tbody>{sheet.rows.map((row, r) =>
              <tr key={r} style={{ height: sheet.heights[r] }}>
                <th scope="row" style={{ top: top[r] }}>{r + 1}</th>
                {row.map((cell, c) => cell && (
                  <td key={c} title={cell.text} rowSpan={cell.rowSpan} colSpan={cell.colSpan}
                    style={top[r] || left[c] ? {
                      ...cell.style, position: "sticky", top: top[r], left: left[c],
                      zIndex: top[r] && left[c] ? 2 : 1,
                    } : cell.style}>{cell.text}</td>
                ))}
              </tr>)}</tbody>
          </table>}
      </div>
      <footer className="preview-sheets">
        {sheets.map((item, i) => <button key={item.name} aria-pressed={active === i}
          onClick={() => setActive(i)}>{item.name}</button>)}
        <span title="图表和图片请打开原文件查看">仅预览单元格</span>
      </footer>
    </>
  );
}
