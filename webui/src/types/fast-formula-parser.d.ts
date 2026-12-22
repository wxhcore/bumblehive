declare module "fast-formula-parser" {
  interface Position { row: number; col: number }
  interface Reference extends Position { sheet: string }
  interface Range { sheet: string; from: Position; to: Position }

  export default class FormulaParser {
    constructor(options: {
      onCell: (reference: Reference) => unknown;
      onRange: (range: Range) => unknown[][];
    });
    functions: Record<string, unknown>;
    parse(formula: string, position: Reference): unknown;
  }
}
