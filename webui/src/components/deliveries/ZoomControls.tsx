export function ZoomControls({ zoom, setZoom, resetTitle }: {
  zoom: number;
  setZoom: (value: number) => void;
  resetTitle: string;
}) {
  return (
    <>
      <button disabled={zoom <= 50} onClick={() => setZoom(zoom - 25)} aria-label="缩小">−</button>
      <button onClick={() => setZoom(100)} title={resetTitle}>{zoom}%</button>
      <button disabled={zoom >= 300} onClick={() => setZoom(zoom + 25)} aria-label="放大">+</button>
    </>
  );
}
