import assert from "node:assert/strict";
import { test } from "node:test";
import ExcelJS from "exceljs";
import { server } from "../helpers/vite.mjs";

const { readWorkbook } = await server.ssrLoadModule("/src/lib/workbook.ts");

test("Excel preview keeps visible sheets and evaluates formulas including zero and false", async () => {
  const book = new ExcelJS.Workbook();
  const sheet = book.addWorksheet("汇总");
  sheet.addRow(["销售", 0, false]);
  sheet.addRow([{ formula: "B1*2", result: 0 }, { formula: "1+2" }, { formula: "2+2", result: 4 }]);
  sheet.addRow([{ formula: "1<0", result: false }]);
  book.addWorksheet("隐藏", { state: "hidden" }).addRow(["hidden"]);
  book.addWorksheet("明细").getCell("B2").value = "AB-123";
  const sheets = await readWorkbook(await book.xlsx.writeBuffer());
  assert.deepEqual(sheets.map(({ name, rows }) => ({
    name, rows: rows.map(row => row.map(cell => cell.text)),
  })), [
    { name: "汇总", rows: [["销售", "0", "false"], ["0", "3", "4"], ["false", "", ""]] },
    { name: "明细", rows: [["", ""], ["", "AB-123"]] },
  ]);
});

test("Excel preview reads styles, dimensions, merged cells, frozen panes and number formats", async () => {
  const book = new ExcelJS.Workbook();
  const sheet = book.addWorksheet("销售", { views: [{ state: "frozen", ySplit: 1, xSplit: 1 }] });
  sheet.mergeCells("A1:B2");
  const title = sheet.getCell("A1");
  title.value = "销售额";
  title.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "004472C4" } };
  title.font = { bold: true, color: { argb: "FFFFFFFF" } };
  title.border = { bottom: { style: "thin", color: { argb: "00BFBFBF" } } };
  sheet.getColumn(1).width = 16;
  sheet.getRow(1).height = 24;
  sheet.addRow([59, { formula: "120*A3", result: 7080 }, { formula: "B3*2" }]);
  sheet.getRow(3).numFmt = "#,##0.00";
  const [data] = await readWorkbook(await book.xlsx.writeBuffer());
  const cell = data.rows[0][0];
  assert.equal(cell.style.backgroundColor, "#4472C4");
  assert.equal(cell.style.fontWeight, "bold");
  assert.equal(cell.style.color, "#FFFFFF");
  assert.equal(cell.style.borderBottom, "1px solid #BFBFBF");
  assert.deepEqual([cell.colSpan, cell.rowSpan, data.rows[1][1]], [2, 2, null]);
  assert.deepEqual([data.widths[0], data.heights[0]], [117, 32]);
  assert.deepEqual([data.frozenColumns, data.frozenRows], [1, 1]);
  assert.deepEqual(data.rows[2].map(cell => cell.text), ["59.00", "7,080.00", "14,160.00"]);
});

test("Excel preview follows dependencies and replaces placeholder caches without editing the file", async () => {
  const book = new ExcelJS.Workbook();
  const sheet = book.addWorksheet("汇总");
  sheet.addRow([{ formula: "SUM(C2:C3)", result: 0 }, { formula: "AVERAGE(C2:C3)" },
    { formula: 'IF(A1>7000,"达标","未达标")' }]);
  sheet.addRow([120, 59, { formula: "A2*B2" }]);
  sheet.addRow([10, 12, { formula: "A3*B3", result: 0 }]);
  book.addWorksheet("详情").addRow([{ formula: "'汇总'!$A$1/2-10+5" }]);
  const buffer = await book.xlsx.writeBuffer();
  const original = Buffer.from(buffer);
  const [summary, detail] = await readWorkbook(buffer);
  assert.deepEqual(summary.rows[0].map(cell => cell.text), ["7200", "3600", "达标"]);
  assert.equal(detail.rows[0][0].text, "3595");
  assert.deepEqual(buffer, original);
});

test("order summaries count nonblank values and format cross-sheet percentages", async () => {
  const book = new ExcelJS.Workbook();
  const orders = book.addWorksheet("订单明细");
  orders.addRow(["A", 240]);
  orders.addRow([0, 180]);
  orders.addRow([false, 120]);
  const summary = book.addWorksheet("汇总");
  summary.addRow([{ formula: "COUNTA(订单明细!A1:A4)" }, { formula: "SUM(订单明细!B1:B3)" }]);
  summary.addRow([{ formula: "IFERROR(订单明细!B1/$B$1,0)" }, { formula: "IFERROR(1/0,0)" }]);
  summary.getRow(2).numFmt = "0.00%";
  const [, data] = await readWorkbook(await book.xlsx.writeBuffer());
  assert.deepEqual(data.rows.map(row => row.map(c => c.text)), [["3", "540"], ["44.44%", "0.00%"]]);
});

test("unsupported functions and circular references preserve saved results or formula text", async () => {
  const book = new ExcelJS.Workbook();
  const sheet = book.addWorksheet("兜底");
  sheet.addRow([{ formula: "CUSTOM(1)", result: 42 }, { formula: "CUSTOM(2)" },
    { formula: "D1" }, { formula: "C1" }, { formula: "B1+1" }, { formula: "1/0" }]);
  sheet.addRow([{ formula: "CUSTOM(3)", result: 0 }, { formula: "CUSTOM(4)", result: false },
    { formula: "C2+1", result: 7 }]);
  const [data] = await readWorkbook(await book.xlsx.writeBuffer());
  assert.deepEqual(data.rows[0].map(cell => cell.text), ["42", "=CUSTOM(2)", "=D1", "=C1", "=B1+1", "=1/0"]);
  assert.deepEqual(data.rows[1].slice(0, 3).map(cell => cell.text), ["0", "false", "7"]);
});

test("Excel preview rejects large sparse sheets before creating the grid", async () => {
  const book = new ExcelJS.Workbook();
  book.addWorksheet("数据").getCell("ZZ1").value = 1;
  await assert.rejects(readWorkbook(await book.xlsx.writeBuffer()), /表格过大/);
});
