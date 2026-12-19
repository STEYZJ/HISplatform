export interface NumericDraftOptions {
  type?: string;
  min?: number;
  max?: number;
  step?: number;
}

export interface NumericParseResult {
  valid: boolean;
  value: number | null;
  error: string | null;
  /** True for an empty or still-in-progress numeric input such as "-". */
  empty: boolean;
}

const FLOAT_PATTERN = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;
const INT_PATTERN = /^[+-]?\d+$/;

export function paramValueToDraft(value: unknown): string {
  if (value === undefined || value === null) return "";
  return String(value);
}

export function parseNumericDraft(raw: string, options: NumericDraftOptions = {}): NumericParseResult {
  const text = raw.trim();
  if (text === "" || /^[+-]?\.?$/.test(text)) {
    return { valid: false, value: null, error: null, empty: true };
  }
  const integer = options.type === "int";
  if (!(integer ? INT_PATTERN : FLOAT_PATTERN).test(text)) {
    return { valid: false, value: null, error: integer ? "请输入整数" : "请输入数字", empty: false };
  }
  const value = Number(text);
  if (!Number.isFinite(value)) {
    return { valid: false, value: null, error: integer ? "请输入整数" : "请输入数字", empty: false };
  }
  if (integer && !Number.isSafeInteger(value)) {
    return { valid: false, value: null, error: "整数超出范围", empty: false };
  }
  if (options.min !== undefined && value < options.min) {
    return { valid: false, value: null, error: `不能小于 ${options.min}`, empty: false };
  }
  if (options.max !== undefined && value > options.max) {
    return { valid: false, value: null, error: `不能大于 ${options.max}`, empty: false };
  }
  if (options.step !== undefined && Number.isFinite(options.step) && options.step > 0) {
    const quotient = value / options.step;
    const tolerance = 1e-9 * Math.max(1, Math.abs(quotient));
    if (!Number.isFinite(quotient) || Math.abs(quotient - Math.round(quotient)) > tolerance) {
      return { valid: false, value: null, error: `步长必须为 ${options.step}`, empty: false };
    }
  }
  return { valid: true, value: integer ? Math.trunc(value) : value, error: null, empty: false };
}

export const MAX_REPEATS = 32;

export interface SeedRepeatsValidation {
  valid: boolean;
  seed: number | null;
  repeats: number | null;
  errors: string[];
}

export function validateSeedRepeats(seedRaw: string, repeatsRaw: string): SeedRepeatsValidation {
  const errors: string[] = [];
  const seedParsed = parseNumericDraft(seedRaw, { type: "int", min: 0 });
  const repeatsParsed = parseNumericDraft(repeatsRaw, { type: "int", min: 1, max: MAX_REPEATS });
  if (!seedParsed.valid) {
    errors.push(seedParsed.empty ? "请填写基础种子" : `基础种子${seedParsed.error}`);
  }
  if (!repeatsParsed.valid) {
    errors.push(repeatsParsed.empty ? "请填写重复次数" : `重复次数${repeatsParsed.error}`);
  }
  return {
    valid: errors.length === 0,
    seed: seedParsed.valid ? seedParsed.value : null,
    repeats: repeatsParsed.valid ? repeatsParsed.value : null,
    errors,
  };
}

export interface RatioValidation {
  valid: boolean;
  train: number | null;
  val: number | null;
  test: number | null;
  errors: string[];
}

function validatePercent(
  label: string,
  raw: string,
  min: number,
  max: number,
  errors: string[],
): number | null {
  const parsed = parseNumericDraft(raw);
  if (!parsed.valid) {
    errors.push(`${label}${parsed.empty ? "不能为空" : parsed.error}`);
    return null;
  }
  const value = parsed.value as number;
  if (value < min || value > max) {
    errors.push(`${label}需在 ${min}–${max}% 之间`);
    return null;
  }
  return value;
}

/** Validate percentage split ratios as entered in the UI (0–100). */
export function validateRatioInputs(trainRaw: string, valRaw: string, testRaw: string): RatioValidation {
  const errors: string[] = [];
  const trainParsed = parseNumericDraft(trainRaw);
  let train: number | null = null;
  if (!trainParsed.valid) {
    errors.push(`训练集比例${trainParsed.empty ? "不能为空" : trainParsed.error}`);
  } else if ((trainParsed.value as number) <= 0 || (trainParsed.value as number) >= 100) {
    errors.push("训练集比例需大于 0 且小于 100%");
  } else {
    train = trainParsed.value;
  }
  const val = validatePercent("验证集比例", valRaw, 0, 100, errors);
  const test = validatePercent("测试集比例", testRaw, 0, 100, errors);
  if (val !== null && val > 90) errors.push("验证集比例不能超过 90%");
  if (test !== null && test > 99) errors.push("测试集比例不能超过 99%");
  if (train !== null && val !== null && test !== null) {
    const total = train + val + test;
    if (Math.abs(total - 100) > 0.01) {
      errors.push(`训练、验证、测试比例之和必须为 100%（当前 ${Number(total.toFixed(2))}%）`);
    }
  }
  return {
    valid: errors.length === 0,
    train,
    val,
    test,
    errors,
  };
}

export interface FixedCountValidation {
  valid: boolean;
  train: number | null;
  val: number | null;
  test: number | null;
  errors: string[];
}

/** Validate per-class fixed counts. Val may be blank, test blank means "remaining". */
export function validateFixedCountInputs(trainRaw: string, valRaw: string, testRaw: string): FixedCountValidation {
  const errors: string[] = [];
  const trainParsed = parseNumericDraft(trainRaw, { type: "int", min: 1 });
  const valParsed = valRaw.trim() === ""
    ? { valid: true, value: 0, error: null, empty: true }
    : parseNumericDraft(valRaw, { type: "int", min: 0 });
  const testParsed = testRaw.trim() === ""
    ? { valid: true, value: null, error: null, empty: true }
    : parseNumericDraft(testRaw, { type: "int", min: 0 });
  if (!trainParsed.valid) {
    errors.push(trainParsed.empty ? "请填写每类训练样本数" : `每类训练样本${trainParsed.error}`);
  }
  if (!valParsed.valid) {
    errors.push(valParsed.empty ? "每类验证样本数格式不正确" : `每类验证样本${valParsed.error}`);
  }
  if (!testParsed.valid) {
    errors.push(testParsed.empty ? "每类测试样本数格式不正确" : `每类测试样本${testParsed.error}`);
  }
  return {
    valid: errors.length === 0,
    train: trainParsed.valid ? trainParsed.value : null,
    val: valParsed.valid ? valParsed.value : null,
    test: testParsed.valid ? testParsed.value : null,
    errors,
  };
}
