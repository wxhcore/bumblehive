import { useEffect, useRef, useState } from "react";
import {
  getDocument, GlobalWorkerOptions, TextLayer,
  type PDFDocumentLoadingTask, type PDFDocumentProxy, type RenderTask,
} from "pdfjs-dist/legacy/build/pdf.mjs";
import workerUrl from "pdfjs-dist/legacy/build/pdf.worker.min.mjs?url";
import { ZoomControls } from "./ZoomControls";

GlobalWorkerOptions.workerSrc = workerUrl;
const assets = new URL("/pdfjs/", window.location.href).href;

interface PdfProps {
  blob: Blob;
  onError: (message: string) => void;
}

export default function PdfPreview({ blob, onError }: PdfProps) {
  const [pdf, setPdf] = useState<PDFDocumentProxy>();
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(100);
  const area = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    let disposed = false;
    let task: PDFDocumentLoadingTask | undefined;
    async function load() {
      const data = await blob.arrayBuffer();
      if (disposed) return;
      task = getDocument({
        data,
        cMapUrl: assets + "cmaps/",
        standardFontDataUrl: assets + "standard_fonts/",
        wasmUrl: assets + "wasm/",
      });
      const document = await task.promise;
      if (!disposed) setPdf(document);
    }
    load().catch(error => {
      if (!disposed) onError(error.name === "PasswordException"
        ? "文档已加密，请打开原文件查看" : "无法读取文档，请打开原文件查看");
    });
    return () => {
      disposed = true;
      void task?.destroy();
    };
  }, [blob, onError]);

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(area.current!);
    return () => observer.disconnect();
  }, []);

  useEffect(() => { area.current?.scrollTo(0, 0); }, [page]);

  return (
    <>
      <div className="preview-pages" ref={area}>
        {pdf && width > 0
          ? <PdfPage pdf={pdf} page={page} width={width * zoom / 100} onError={onError} />
          : <div className="file-status">正在加载预览…</div>}
      </div>
      {pdf && <footer className="preview-toolbar">
        <button disabled={page === 1} onClick={() => setPage(page - 1)} aria-label="上一页">‹</button>
        <span>{page} / {pdf.numPages}</span>
        <button disabled={page >= pdf.numPages} onClick={() => setPage(page + 1)} aria-label="下一页">›</button>
        <ZoomControls zoom={zoom} setZoom={setZoom} resetTitle="适应宽度" />
      </footer>}
    </>
  );
}

function PdfPage({ pdf, page, width, onError }: {
  pdf: PDFDocumentProxy;
  page: number;
  width: number;
  onError: PdfProps["onError"];
}) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const container = host.current!;
    let disposed = false;
    let render: RenderTask | undefined;
    let text: TextLayer | undefined;
    async function draw() {
      const source = await pdf.getPage(page);
      if (disposed) return;
      const scale = width / source.getViewport({ scale: 1 }).width;
      const viewport = source.getViewport({ scale });
      const ratio = Math.min(window.devicePixelRatio, Math.sqrt(16_000_000 / (width * viewport.height)));
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(width * ratio);
      canvas.height = Math.ceil(viewport.height * ratio);
      canvas.style.width = width + "px";
      canvas.style.height = viewport.height + "px";
      const layer = document.createElement("div");
      layer.className = "pdf-text";
      layer.style.setProperty("--total-scale-factor", String(scale * viewport.userUnit));
      container.replaceChildren(canvas, layer);
      render = source.render({ canvas, viewport, transform: [ratio, 0, 0, ratio, 0, 0] });
      await render.promise;
      if (disposed) return;
      text = new TextLayer({ textContentSource: source.streamTextContent(), container: layer, viewport });
      await text.render();
    }
    draw().catch(() => {
      if (!disposed && !text) onError("无法显示此页，请打开原文件查看");
    });
    return () => {
      disposed = true;
      render?.cancel();
      text?.cancel();
      container.replaceChildren();
    };
  }, [pdf, page, width, onError]);
  return <div className="pdf-page" ref={host} aria-label={`第 ${page} 页`} />;
}
