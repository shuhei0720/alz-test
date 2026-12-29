// 数を見せる部品。数字の札、割合の棒、日ごとの棒グラフ、内訳の横棒。
// 色は 1 色（藍）。値は、いつも文字でも読める（棒の先の数字、表）。色だけでは伝えない。
import { type KeyboardEvent, type ReactNode, useId, useState } from "react";
import { Link } from "react-router";
import { compact, percent } from "../format";
import { defineText, useText } from "../i18n";

const TEXT = defineText(
  {
    showTable: "表で見る",
    budget: (ratio: string) => `予算の ${ratio}`,
    columns: (title: string) => `${title}。左右の矢印キーで、日ごとの値を読めます。`,
  },
  {
    showTable: "Show as a table",
    budget: (ratio: string) => `${ratio} of the budget`,
    columns: (title: string) => `${title}. Use the left and right arrow keys to read each day.`,
  },
);

/** 数字の札。題、大きな数字、その下の補足。`to` を渡すと、札の全体がリンクになる。 */
export function Tile({
  label,
  value,
  to,
  children,
}: {
  label: string;
  value: ReactNode;
  to?: string;
  children?: ReactNode;
}) {
  const body = (
    <>
      <span className="tile__label">{label}</span>
      <span className="tile__value">{value}</span>
      {children && <span className="tile__note">{children}</span>}
    </>
  );
  return to ? (
    <Link className="tile" to={to} replace>
      {body}
    </Link>
  ) : (
    <div className="tile">{body}</div>
  );
}

/** 割合の棒。`tone` は、状態（良い、注意、超過）を示すときだけ変える。 */
export function Meter({
  value,
  label,
  tone = "plain",
}: {
  /** 0〜1。1 を超えた分は、棒の端で止める。 */
  value: number;
  /** 読み上げる言葉（「予算の 82%」など）。 */
  label: string;
  tone?: "plain" | "ok" | "warn" | "danger";
}) {
  const width = Math.max(0, Math.min(1, value)) * 100;
  return (
    <span className="gauge" data-tone={tone} role="img" aria-label={label}>
      <i className="gauge__fill" style={{ width: `${width}%` }} />
    </span>
  );
}

/** 予算に対する割合の棒。8 割を超えたら注意、予算を超えたら超過の色。 */
export function BudgetMeter({ amount, budget }: { amount: number; budget: number }) {
  const text = useText(TEXT);
  const ratio = budget > 0 ? amount / budget : 0;
  return (
    <Meter
      value={ratio}
      label={text.budget(percent(ratio))}
      tone={ratio > 1 ? "danger" : ratio > 0.8 ? "warn" : "plain"}
    />
  );
}

/** 目盛り。0 から、最大の値を含む切りのよい数まで、4 つ前後。 */
function ticks(max: number) {
  if (max <= 0) return [0, 1];
  const rough = max / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((n) => n * power).find((n) => n >= rough) ?? rough;
  const found = [];
  for (let value = 0; value < max + step; value += step) found.push(value);
  return found;
}

type Column = { key: string; label: string; value: number };

/** 日ごとの値の図。棒グラフと、同じ値の表を切り替えられる。 */
export function DailyFigure({
  title,
  head,
  columns,
  format,
  axis,
  note,
}: {
  title: string;
  /** 表の見出し（日付、値）。 */
  head: [string, string];
  columns: Column[];
  /** 値の書き方。 */
  format: (value: number) => string;
  /** 横の目盛りに出す文字。出さない棒は、空。 */
  axis: (column: Column, index: number) => string;
  /** 図の下に添える文。 */
  note?: string;
}) {
  const text = useText(TEXT);
  const [table, setTable] = useState(false);
  return (
    <figure className="figure">
      <figcaption className="figure__head">
        <span className="figure__title">{title}</span>
        <button
          type="button"
          className="button button--ghost"
          aria-pressed={table}
          onClick={() => setTable(!table)}
        >
          {text.showTable}
        </button>
      </figcaption>
      {table ? (
        <table className="plain figure__table">
          <thead>
            <tr>
              <th scope="col">{head[0]}</th>
              <th scope="col">{head[1]}</th>
            </tr>
          </thead>
          <tbody>
            {columns.map((column) => (
              <tr key={column.key}>
                <th scope="row">{column.label}</th>
                <td>{format(column.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Columns title={title} columns={columns} format={format} axis={axis} />
      )}
      {note && <p className="figure__note">{note}</p>}
    </figure>
  );
}

/** 日ごとの棒グラフ。棒に合わせる（指す、または左右の矢印キー）と、その日の値を出す。 */
function Columns({
  title,
  columns,
  format,
  axis,
}: {
  title: string;
  columns: Column[];
  /** 値の書き方。 */
  format: (value: number) => string;
  /** 横の目盛りに出す文字。出さない棒は、空。 */
  axis: (column: Column, index: number) => string;
}) {
  const text = useText(TEXT);
  const [active, setActive] = useState(-1);
  const id = useId();
  const scale = ticks(Math.max(0, ...columns.map((column) => column.value)));
  const top = scale[scale.length - 1] ?? 1;
  const shown = columns[active];

  const move = (event: KeyboardEvent) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const from = active < 0 ? (step > 0 ? -1 : columns.length) : active;
    setActive(Math.max(0, Math.min(columns.length - 1, from + step)));
  };

  return (
    <div className="columns-chart">
      <div className="columns-chart__scale" aria-hidden="true">
        {scale.map((value) => (
          <span key={value} style={{ bottom: `${(value / top) * 100}%` }}>
            {compact(value)}
          </span>
        ))}
      </div>
      <div
        className="columns-chart__plot"
        role="img"
        aria-label={text.columns(title)}
        aria-describedby={shown ? id : undefined}
        // biome-ignore lint/a11y/noNoninteractiveTabindex: グラフの中を、矢印キーで読めるようにする
        tabIndex={0}
        onKeyDown={move}
        onBlur={() => setActive(-1)}
        onPointerLeave={() => setActive(-1)}
      >
        {scale.map((value) => (
          <i
            key={value}
            className="columns-chart__line"
            style={{ bottom: `${(value / top) * 100}%` }}
          />
        ))}
        {columns.map((column, index) => (
          <div
            key={column.key}
            className="columns-chart__slot"
            data-active={index === active}
            onPointerEnter={() => setActive(index)}
            onPointerDown={() => setActive(index)}
          >
            {column.value > 0 && (
              <span style={{ height: `max(${(column.value / top) * 100}%, 2px)` }} />
            )}
          </div>
        ))}
        {shown && (
          <p
            className="columns-chart__tip"
            id={id}
            role="status"
            data-side={active > columns.length / 2 ? "left" : "right"}
            style={
              active > columns.length / 2
                ? { right: `${(1 - active / columns.length) * 100}%` }
                : { left: `${((active + 1) / columns.length) * 100}%` }
            }
          >
            <b>{format(shown.value)}</b>
            <span>{shown.label}</span>
          </p>
        )}
      </div>
      <div className="columns-chart__axis" aria-hidden="true">
        {columns.map((column, index) => (
          <span key={column.key}>{axis(column, index)}</span>
        ))}
      </div>
    </div>
  );
}

export type Bar = { key: string; name: ReactNode; title?: string; value: number; quiet?: boolean };

/** 内訳の横棒。大きい順に並べた表。棒の先に、値を 1 つ書く。 */
export function Ranked({
  caption,
  head,
  bars,
  format,
}: {
  caption: string;
  /** 欄の見出し（名前の欄、値の欄）。 */
  head: [string, string];
  bars: Bar[];
  format: (value: number) => string;
}) {
  const top = Math.max(0, ...bars.map((bar) => bar.value));
  return (
    <table className="ranked">
      <caption className="visually-hidden">{caption}</caption>
      <thead className="visually-hidden">
        <tr>
          <th scope="col">{head[0]}</th>
          <th scope="col">{head[1]}</th>
        </tr>
      </thead>
      <tbody>
        {bars.map((bar) => (
          <tr key={bar.key} data-quiet={bar.quiet || undefined}>
            <th scope="row" title={bar.title}>
              {bar.name}
            </th>
            <td>
              <span className="ranked__bar">
                <i
                  className="ranked__fill"
                  style={{ width: `${top > 0 ? Math.max(0, bar.value / top) * 100 : 0}%` }}
                />
              </span>
              <span className="ranked__value">{format(bar.value)}</span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
