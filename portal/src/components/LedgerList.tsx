// 台帳の一覧。数の札、絞り込み、CSV の保存、押すと開く行を、どの台帳でも同じ形で出す。
import { ChevronDown, ChevronRight, Download, Search } from "lucide-react";
import { Fragment, type ReactNode, useState } from "react";
import { count } from "../format";
import { defineText, useText } from "../i18n";
import { Tile } from "./Charts";
import { Empty } from "./States";

const TEXT = defineText(
  {
    all: "全部",
    everything: "すべて",
    number: (value: number) => `${count(value)} 件`,
    shown: (shown: number, all: number) =>
      `${count(shown)} 件を表示しています（全部で ${count(all)} 件）。`,
    save: "CSV で保存",
    noMatchNote: "絞り込みを変えてください。",
  },
  {
    all: "All",
    everything: "All",
    number: (value: number) => count(value),
    shown: (shown: number, all: number) => `Showing ${count(shown)} of ${count(all)}.`,
    save: "Save as CSV",
    noMatchNote: "Change the filters.",
  },
);

/** 選んで絞り込む項目。`options` は、値と、画面に出す名前。 */
type Choice<Row> = {
  key: string;
  label: string;
  of: (row: Row) => string;
  options: readonly (readonly [value: string, name: string])[];
};

type Column<Row> = {
  title: string;
  /** 長い値を、折り返す。 */
  wrap?: boolean;
  cell: (row: Row) => ReactNode;
};

export function LedgerList<Row>({
  name,
  text: page,
  rows,
  counts,
  choices,
  words,
  first,
  columns,
  keyOf,
  details,
  save,
}: {
  /** 台帳の名前。行の中身の要素の ID に使う。 */
  name: string;
  /** その台帳だけの文。 */
  text: {
    caption: string;
    counts: string;
    search: string;
    searchPlaceholder: string;
    noMatch: string;
  };
  rows: Row[];
  /** 全部の数と並べる、数の札。 */
  counts: { label: string; value: number }[];
  choices: Choice<Row>[];
  /** 文字で探すときに見る値。 */
  words: (row: Row) => (string | null | undefined)[];
  /** 先頭の列。押すと、行の中身が開く。`note` は、名前の下に添えるもの。 */
  first: { title: string; name: (row: Row) => ReactNode; note?: (row: Row) => ReactNode };
  columns: Column<Row>[];
  keyOf: (row: Row) => string;
  details: (row: Row) => ReactNode;
  save: (rows: Row[]) => void;
}) {
  const text = useText(TEXT);
  const [typed, setTyped] = useState("");
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [opened, setOpened] = useState<string[]>([]);

  const wanted = typed.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const shown = rows.filter((row) => {
    if (choices.some(({ key, of }) => picked[key] && of(row) !== picked[key])) return false;
    const haystack = words(row).join(" ").toLowerCase();
    return wanted.every((word) => haystack.includes(word));
  });
  const toggle = (key: string) =>
    setOpened(opened.includes(key) ? opened.filter((item) => item !== key) : [...opened, key]);

  return (
    <>
      <ul className="tiles" aria-label={page.counts}>
        {[{ label: text.all, value: rows.length }, ...counts].map(({ label, value }) => (
          <li key={label}>
            <Tile label={label} value={text.number(value)} />
          </li>
        ))}
      </ul>
      <div className="ledger__filters">
        <label className="field ledger__search">
          <Search className="field__icon" size={15} aria-hidden="true" />
          <span className="visually-hidden">{page.search}</span>
          <input
            type="search"
            placeholder={page.searchPlaceholder}
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
        </label>
        {choices.map(({ key, label, options }) => (
          <label className="ledger__choice" key={key}>
            {label}
            <select
              value={picked[key] ?? ""}
              onChange={(event) => setPicked({ ...picked, [key]: event.target.value })}
            >
              <option value="">{text.everything}</option>
              {options.map(([value, option]) => (
                <option key={value} value={value}>
                  {option}
                </option>
              ))}
            </select>
          </label>
        ))}
      </div>
      <div className="ledger__tools">
        <p className="entry__note" aria-live="polite">
          {text.shown(shown.length, rows.length)}
        </p>
        <button
          type="button"
          className="button button--ghost"
          disabled={shown.length === 0}
          onClick={() => save(shown)}
        >
          <Download size={15} aria-hidden="true" /> {text.save}
        </button>
      </div>
      {shown.length === 0 ? (
        <Empty title={page.noMatch}>
          <p>{text.noMatchNote}</p>
        </Empty>
      ) : (
        <table className="plain stack ledger">
          <caption className="visually-hidden">{page.caption}</caption>
          <thead>
            <tr>
              <th scope="col">{first.title}</th>
              {columns.map(({ title }) => (
                <th scope="col" key={title}>
                  {title}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => {
              const key = keyOf(row);
              const open = opened.includes(key);
              const more = `${name}-more-${key.replaceAll(/[^a-z0-9-]/g, "-")}`;
              return (
                <Fragment key={key}>
                  <tr data-open={open}>
                    <th scope="row" className="plain__wrap">
                      <button
                        type="button"
                        className="ledger__toggle"
                        aria-expanded={open}
                        aria-controls={more}
                        onClick={() => toggle(key)}
                      >
                        {open ? (
                          <ChevronDown size={15} aria-hidden="true" />
                        ) : (
                          <ChevronRight size={15} aria-hidden="true" />
                        )}
                        {first.name(row)}
                      </button>
                      {first.note?.(row)}
                    </th>
                    {columns.map(({ title, wrap, cell }) => (
                      <td
                        key={title}
                        data-label={title}
                        className={wrap ? "plain__wrap" : undefined}
                      >
                        {cell(row)}
                      </td>
                    ))}
                  </tr>
                  {open && (
                    <tr className="ledger__more" id={more}>
                      <td colSpan={columns.length + 1}>{details(row)}</td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}
    </>
  );
}

/** いまある行に出てくる値だけを、選べるようにする。`order` があれば、その順に並べる。 */
export function optionsOf<Value extends string>(
  values: Value[],
  names: Record<Value, string> | ((value: Value) => string),
  order?: Value[],
): (readonly [Value, string])[] {
  const found = new Set(values);
  const kept = order ? order.filter((value) => found.has(value)) : [...found];
  return kept.map((value) => [value, typeof names === "function" ? names(value) : names[value]]);
}
