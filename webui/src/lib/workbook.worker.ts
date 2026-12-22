import { readWorkbook, WorkbookPreviewError } from "./workbook";

self.onmessage = async ({ data }: MessageEvent<ArrayBuffer>) => {
  try {
    self.postMessage({ sheets: await readWorkbook(data) });
  } catch (error) {
    self.postMessage({ error: error instanceof WorkbookPreviewError
      ? error.message : "无法读取表格，请打开原文件查看" });
  }
};
