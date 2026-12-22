import ExcelJS, { type Cell, type Workbook } from "exceljs";
import FormulaParser from "fast-formula-parser";

// Restrict preview calculations to local, deterministic operations.
const functions = new Set([
  "SUM", "AVERAGE", "MIN", "MAX", "COUNT", "COUNTA", "COUNTIF", "SUMIF", "AVERAGEIF",
  "IF", "IFERROR", "AND", "OR", "NOT", "ABS", "ROUND", "ROUNDUP", "ROUNDDOWN", "INT", "MOD", "PRODUCT",
]);

type Scalar = number | string | boolean;

export function excelSerial(date: Date, date1904: boolean) {
  return date.getTime() / 86400000 + (date1904 ? 24107 : 25569);
}

export function workbookFormulas(book: Workbook) {
  const sheets = new Map(book.worksheets.map(sheet => [sheet.name.toLowerCase(), sheet]));
  const results = new Map<Cell, Scalar | null | undefined>();
  // A parser holds its current token stream. Nested references need a separate parser.
  const parsers: FormulaParser[] = [];
  let depth = 0;
  let remaining = 1_000_000;

  function read(sheet: string, row: number, col: number) {
    const target = sheets.get(sheet.toLowerCase());
    if (!target || --remaining < 0) throw new Error("Unavailable reference");
    const cell = target.findRow(row)?.findCell(col);
    if (!cell || cell.type === ExcelJS.ValueType.Merge) return null;
    const value = cell.type === ExcelJS.ValueType.Formula ? calculate(cell) ?? cell.result : cell.value;
    if (value === undefined) throw new Error("Unresolved formula");
    if (value instanceof Date) return excelSerial(value, !!book.properties.date1904);
    if (value && typeof value === "object") {
      if ("error" in value) throw new Error(value.error);
      return cell.text;
    }
    return value;
  }

  function createParser() {
    const parser = new FormulaParser({
      onCell: ({ sheet, row, col }) => read(sheet, row, col),
      onRange: ({ sheet, from, to }) => {
        const rows = to.row - from.row + 1;
        const cols = to.col - from.col + 1;
        if (rows * cols > 100_000) throw new Error("Range too large");
        return Array.from({ length: rows }, (_, r) =>
          Array.from({ length: cols }, (_, c) => read(sheet, from.row + r, from.col + c)));
      },
    });
    // The parser has COUNT but lacks COUNTA. Empty strings and zero count as values.
    parser.functions.COUNTA = (...args: { value: unknown }[]) =>
      args.flatMap(arg => Array.isArray(arg.value) ? arg.value.flat() : [arg.value])
        .filter(value => value != null).length;
    for (const name of Object.keys(parser.functions)) {
      if (!functions.has(name)) delete parser.functions[name];
    }
    return parser;
  }

  function calculate(cell: Cell): Scalar | undefined {
    const previous = results.get(cell);
    if (previous === null) throw new Error("Circular reference");
    if (results.has(cell)) return previous;
    if (depth >= 32) return undefined;
    results.set(cell, null);
    depth++;
    try {
      const parser = parsers[depth - 1] ??= createParser();
      const { row, col, sheetName } = cell.fullAddress;
      const value = parser.parse(cell.formula, { row, col, sheet: sheetName });
      if (typeof value === "string" || typeof value === "boolean" ||
          (typeof value === "number" && Number.isFinite(value))) {
        results.set(cell, value);
        return value;
      }
    } catch {
      // Unsupported expressions fall back to the saved value or formula text.
    } finally {
      depth--;
    }
    results.set(cell, undefined);
    return undefined;
  }
  return calculate;
}
