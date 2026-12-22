import ExcelJS, { type Border, type Cell, type Color } from "exceljs";
import SSF from "ssf";
import type { CSSProperties } from "react";
import type { WorkbookCell, Worksheet } from "../api/deliveries";
import { excelSerial, workbookFormulas } from "./workbook-formulas";

export class WorkbookPreviewError extends Error {}

function color(value?: Partial<Color>) {
  // Some writers store opaque RGB with a leading 00 in the ARGB field.
  if (value?.argb && /^(?:[\da-f]{2})?[\da-f]{6}$/i.test(value.argb)) return "#" + value.argb.slice(-6);
  if (value?.theme === 0) return "#ffffff";
  if (value?.theme === 1) return "#000000";
}

function border({ style, color: shade }: Partial<Border>) {
  if (!style) return undefined;
  const width = style === "thick" || style === "double" ? 3 : style.startsWith("medium") ? 2 : 1;
  const line = style === "double" || style === "dotted" ? style : /dash/i.test(style) ? "dashed" : "solid";
  return `${width}px ${line} ${color(shade) ?? "#000"}`;
}

function cellStyle(cell: Cell, numeric: boolean): CSSProperties {
  const { font, alignment, fill, border: edges } = cell;
  const style: CSSProperties = {};
  if (font?.bold) style.fontWeight = "bold";
  if (font?.italic) style.fontStyle = "italic";
  if (font?.size) style.fontSize = `${font.size}pt`;
  if (font?.name) style.fontFamily = `"${font.name}", Arial, sans-serif`;
  if (font?.color) style.color = color(font.color);
  if (font?.underline && font.underline !== "none") style.textDecoration = "underline";
  if (font?.strike) style.textDecoration = "line-through";
  if (fill?.type === "pattern" && fill.pattern === "solid") style.backgroundColor = color(fill.fgColor);
  const horizontal = alignment?.horizontal;
  if (horizontal === "left" || horizontal === "center" || horizontal === "right" || horizontal === "justify") {
    style.textAlign = horizontal;
  } else if (numeric) style.textAlign = "right";
  if (alignment?.vertical) style.verticalAlign = alignment.vertical;
  if (alignment?.wrapText) style.whiteSpace = "pre-wrap";
  if (edges?.left) style.borderLeft = border(edges.left);
  if (edges?.right) style.borderRight = border(edges.right);
  if (edges?.top) style.borderTop = border(edges.top);
  if (edges?.bottom) style.borderBottom = border(edges.bottom);
  return style;
}

function displayCell(cell: Cell, date1904: boolean, calculate: ReturnType<typeof workbookFormulas>): WorkbookCell {
  const formula = cell.type === ExcelJS.ValueType.Formula;
  const value = formula ? calculate(cell) ?? cell.result : cell.value;
  if (formula && value == null) {
    return { text: `=${cell.formula}`, style: { ...cellStyle(cell, false), whiteSpace: "pre-wrap" } };
  }
  const numeric = typeof value === "number" || value instanceof Date;
  const style = cellStyle(cell, numeric);
  if (numeric && cell.numFmt && cell.numFmt !== "General") {
    const serial = value instanceof Date ? excelSerial(value, date1904) : value;
    try {
      return { text: SSF.format(cell.numFmt, serial, { date1904 }), style };
    } catch {
      // Preserve the raw value when the format is unsupported.
    }
  }
  const text = value instanceof Date ? value.toISOString().replace(/(T00:00:00)?\.000Z$/, "").replace("T", " ")
    : value && typeof value === "object" ? ("error" in value ? value.error : cell.text)
    : String(value ?? "");
  return { text, style };
}

export async function readWorkbook(data: ArrayBuffer): Promise<Worksheet[]> {
  const book = new ExcelJS.Workbook();
  await book.xlsx.load(data, { ignoreNodes: ["drawing", "tableParts"] });
  const sheets = book.worksheets.filter(sheet => sheet.state === "visible");
  if (!sheets.length) throw new WorkbookPreviewError("没有可预览的工作表");
  const calculate = workbookFormulas(book);
  let remaining = 100_000;
  let characters = 0;
  return sheets.map(sheet => {
    const columns = sheet.columnCount;
    remaining -= sheet.rowCount * Math.max(1, columns);
    if (remaining < 0 || columns > 512) throw new WorkbookPreviewError("表格过大，请打开原文件查看");
    const widths = Array.from({ length: columns }, (_, i) => {
      const width = sheet.getColumn(i + 1).width ?? sheet.properties.defaultColWidth;
      return width ? Math.round(width * 7 + 5) : 92;
    });
    const heights: number[] = [];
    const rows: Worksheet["rows"] = [];
    for (let r = 0; r < sheet.rowCount; r++) {
      const row = sheet.getRow(r + 1);
      heights.push(Math.round((row.height ?? sheet.properties.defaultRowHeight ?? 15) * 96 / 72));
      const cells: Worksheet["rows"][number] = [];
      rows.push(cells);
      for (let c = 0; c < columns; c++) {
        const cell = row.getCell(c + 1);
        if (cell.type === ExcelJS.ValueType.Merge) {
          const master = cell.master.fullAddress;
          const anchor = rows[master.row - 1][master.col - 1]!;
          anchor.colSpan = Math.max(anchor.colSpan ?? 1, c + 2 - master.col);
          anchor.rowSpan = r + 2 - master.row;
          cells.push(null);
          continue;
        }
        const display = displayCell(cell, !!book.properties.date1904, calculate);
        characters += display.text.length;
        if (characters > 4_000_000) throw new WorkbookPreviewError("表格过大，请打开原文件查看");
        cells.push(display);
      }
    }
    const view = sheet.views?.find(view => view.state === "frozen");
    return {
      name: sheet.name, rows, widths, heights,
      frozenRows: view?.state === "frozen" ? view.ySplit ?? 0 : 0,
      frozenColumns: view?.state === "frozen" ? view.xSplit ?? 0 : 0,
    };
  });
}
