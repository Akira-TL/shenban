function formatter(timezone: string): Intl.DateTimeFormat {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    numberingSystem: "latn",
  });
}

function part(
  parts: readonly Intl.DateTimeFormatPart[],
  type: Intl.DateTimeFormatPartTypes,
): number {
  const value = Number(parts.find((item) => item.type === type)?.value);
  if (!Number.isInteger(value)) throw new Error("日期与家庭时区无法核对，请重新读取儿童资料。");
  return value;
}

export function familyDate(instant: number, timezone: string): string {
  if (!Number.isFinite(instant)) throw new Error("日期无效，请重新选择有效期。");
  const parts = formatter(timezone).formatToParts(instant);
  const year = String(part(parts, "year")).padStart(4, "0");
  const month = String(part(parts, "month")).padStart(2, "0");
  const day = String(part(parts, "day")).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function editableDate(expiresAt: string, timezone: string): string {
  const instant = Date.parse(expiresAt);
  const fraction = expiresAt.match(/\.(\d+)(?:Z|[+-]\d{2}:\d{2})$/)?.[1];
  const belowMillisecond = instant % 1000 === 0 && fraction !== undefined && /[1-9]/.test(fraction);
  return familyDate(instant - (belowMillisecond ? 0 : 1), timezone);
}

export function expiryFromDate(date: string, timezone: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error("请选择完整的有效日期。");
  const next = new Date(`${date}T00:00:00Z`);
  if (!Number.isFinite(next.getTime()) || next.toISOString().slice(0, 10) !== date)
    throw new Error("所选日期不存在，请重新选择。");
  next.setUTCDate(next.getUTCDate() + 1);
  const format = formatter(timezone);
  const target = next.getTime();
  let candidate = target;
  for (let attempt = 0; attempt < 6; attempt++) {
    const parts = format.formatToParts(candidate);
    const local = Date.UTC(
      part(parts, "year"),
      part(parts, "month") - 1,
      part(parts, "day"),
      part(parts, "hour"),
      part(parts, "minute"),
      part(parts, "second"),
    );
    const corrected = target - (local - candidate);
    if (candidate === corrected) break;
    candidate = corrected;
  }
  const parts = format.formatToParts(candidate);
  if (
    familyDate(candidate, timezone) !== next.toISOString().slice(0, 10) ||
    part(parts, "hour") !== 0 ||
    part(parts, "minute") !== 0 ||
    part(parts, "second") !== 0
  )
    throw new Error("所选日期在家庭时区没有可用的零点，请选择相邻日期。");
  return new Date(candidate).toISOString();
}
