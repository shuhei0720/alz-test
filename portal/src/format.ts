// 数や日付の書き方。どの画面でも、同じ書き方にする。言語は、画面で選んだもの（i18n.tsx）。
import { currentLanguage, locale } from "./i18n";

/** 金額。通貨の記号つき。 */
export function money(value: number, currency: string) {
  return new Intl.NumberFormat(locale(), { style: "currency", currency }).format(value);
}

/** 金額の目盛り。大きい数は、短く書く（1.2万）。 */
export function compact(value: number) {
  return new Intl.NumberFormat(locale(), { notation: "compact", maximumFractionDigits: 1 }).format(
    value,
  );
}

/** 割合。0〜1 を、% で。 */
export function percent(value: number, digits = 0) {
  return new Intl.NumberFormat(locale(), {
    style: "percent",
    maximumFractionDigits: digits,
  }).format(value);
}

/** 増減。前と比べた割合を、符号つきで。前が 0 なら、空。 */
export function change(now: number, before: number) {
  if (before <= 0) return "";
  const ratio = (now - before) / before;
  return `${ratio > 0 ? "+" : ""}${percent(ratio)}`;
}

/** 月（YYYY-MM）を「2026年12月」（英語は「Dec 2026」）の形に。 */
export function monthName(month: string) {
  const [year, number] = month.split("-");
  if (currentLanguage() === "ja") return `${year}年${Number(number)}月`;
  return new Intl.DateTimeFormat(locale(), {
    year: "numeric",
    month: "short",
    timeZone: "UTC",
  }).format(Date.UTC(Number(year), Number(number) - 1, 1));
}

/** 日付（YYYY-MM-DD）を「12月5日」（英語は「Dec 5」）の形に。 */
export function dayName(date: string) {
  const [year, month, day] = date.split("-");
  if (currentLanguage() === "ja") return `${Number(month)}月${Number(day)}日`;
  return new Intl.DateTimeFormat(locale(), {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  }).format(Date.UTC(Number(year), Number(month) - 1, Number(day)));
}

/** リソース ID を、名前と、その手前（リソースグループと種類）に分ける。ID でなければ、そのまま。 */
export function resourceName(id: string) {
  const parts = id.split("/").filter(Boolean);
  if (!id.startsWith("/") || parts.length < 2) return { name: id, where: "" };
  const group = /\/resourcegroups\/([^/]+)/i.exec(id)?.[1] ?? "";
  const provider = /\/providers\/(.+)\/[^/]+$/i.exec(id)?.[1] ?? "";
  const name = parts[parts.length - 1] ?? id;
  const japanese = currentLanguage() === "ja";
  if (parts.length === 2)
    return { name: japanese ? "サブスクリプション自体" : "The subscription itself", where: "" };
  return { name, where: [group, provider].filter(Boolean).join(japanese ? " ・ " : " · ") };
}

/** 個数。3 桁ごとに区切る。 */
export function count(value: number) {
  return new Intl.NumberFormat(locale()).format(value);
}

/** プレフィックス長（/24 など）の範囲に入る、アドレスの数。IPv4。 */
export function addressesIn(prefixLength: number) {
  return 2 ** (32 - prefixLength);
}

// 日時の書き方。言語ごとに 1 つ作って、使い回す。
const TIMES = new Map<string, Intl.DateTimeFormat>();

/** 日時（ISO 8601）を、日付と時刻で。 */
export function timeName(value: string) {
  const key = locale();
  let format = TIMES.get(key);
  if (!format) {
    format = new Intl.DateTimeFormat(key, { dateStyle: "medium", timeStyle: "short" });
    TIMES.set(key, format);
  }
  return format.format(new Date(value));
}

/** 日時（ISO 8601）を「2026/12/05」の形に。読めなければ、空。 */
export function dateName(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat(locale(), { dateStyle: "medium" }).format(date);
}

/** CSV の 1 つの欄。区切りや引用符、改行を含むものは、引用符で囲む。表計算ソフトが式として読まないよう、
 * 式の頭の文字（=、+、-、@）で始まるものには、頭に ' を付ける。 */
function csvCell(value: string | number) {
  let text = String(value);
  if (/^[=+\-@]/.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

/**
 * 表を CSV にして、ブラウザーに保存させる。ファイルの名前は、`name` と今日の日付（その人の時刻で）。
 * 表計算ソフトが文字コードを取り違えないよう、頭に BOM を付ける。
 */
export function saveCsv(name: string, lines: (string | number)[][]) {
  const csv = lines.map((line) => line.map(csvCell).join(",")).join("\r\n");
  const now = new Date();
  const day = [now.getFullYear(), now.getMonth() + 1, now.getDate()]
    .map((part) => String(part).padStart(2, "0"))
    .join("-");
  const url = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${name}-${day}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}
