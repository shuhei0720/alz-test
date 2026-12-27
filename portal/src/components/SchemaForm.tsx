// 申請のフォーム。CI が検証に使う JSON Schema から、入力欄を作る（FR-PRT-03、FR-PRT-27）。
// 項目の名前（title）と説明（description）は、スキーマに書いてあるものを、そのまま出す。
// 値の検査は、API が行う。直すところは、位置（/networks/japaneast/size の形）で返ってくるので、その欄の下に出す。
import { Plus, Trash2 } from "lucide-react";
import { createContext, type ReactNode, useContext, useState } from "react";
import type { Problem, Schema } from "../api";
import { defineText, textOf, useText } from "../i18n";

const TEXT = defineText(
  {
    nth: (n: number) => `${n} つ目`,
    cost: (what: string) => `費用がかかる: ${what}`,
    unavailable: (why: string) => `いまは選べません: ${why}`,
    required: "必須",
    optional: "任意",
    choose: "選んでください",
    byDefault: (value: string) => `既定（${value}）`,
    fixed: "（決まった値。変えられません）",
    own: "この払い出しだけの内容を決める（外すと、全体の既定に従う）",
    none: "まだ、ありません。",
    remove: "外す",
    removeItem: (name: string) => `${name} を外す`,
    add: (title: string) => `${title}を足す`,
    newName: (title: string) => `足す${title}の名前`,
    taken: "同じ名前が、もうあります",
    malformed: "名前の形が、合っていません",
  },
  {
    nth: (n: number) => {
      const tens = n % 100;
      const suffix = tens >= 11 && tens <= 13 ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th");
      return `${n}${suffix}`;
    },
    cost: (what: string) => `Cost: ${what}`,
    unavailable: (why: string) => `Not available for now: ${why}`,
    required: "Required",
    optional: "Optional",
    choose: "Choose one",
    byDefault: (value: string) => `Default (${value})`,
    fixed: " (fixed value; cannot be changed)",
    own: "Set this for this landing zone only (when cleared, the overall default applies)",
    none: "None yet.",
    remove: "Remove",
    removeItem: (name: string) => `Remove ${name}`,
    add: (title: string) => `Add to ${title}`,
    newName: (title: string) => `Name to add to ${title}`,
    taken: "This name is already there",
    malformed: "The name is not in the right form",
  },
);

type Value = unknown;
type Dict = Record<string, Value>;

type FieldProps = {
  schema: Schema;
  value: Value;
  /** 書かないことにするときは、undefined を渡す。 */
  onChange: (value: Value) => void;
  /** フォームの中の位置。直すところの位置と、同じ形。 */
  path: string;
  required: boolean;
  problems: Problem[];
};

const DATE = "^\\d{4}-\\d{2}-\\d{2}$";

export function fieldId(path: string) {
  return `field${path.replaceAll("/", "-")}`;
}

/** 文字の欄に、選べる値の一覧（datalist）を付ける位置。一覧は、フォームを使う側が `listId` の id で置く。 */
const Lists = createContext<readonly string[]>([]);

export function listId(path: string) {
  return `${fieldId(path)}-list`;
}

/** 位置を、項目の名前の並びにする（「ネットワーク › japaneast › VNet の大きさ」の形）。 */
export function labelOf(schema: Schema, location: string) {
  const names: string[] = [];
  let node: Schema | undefined = schema;
  for (const part of location.split("/").filter(Boolean)) {
    if (node?.properties?.[part]) {
      node = node.properties[part];
      names.push(node.title ?? part);
    } else if (node?.items && /^\d+$/.test(part)) {
      node = node.items;
      names.push(textOf(TEXT).nth(Number(part) + 1));
    } else if (typeof node?.additionalProperties === "object") {
      // 名前から値への対応（リージョン、タグ）。名前を、そのまま出す。
      node = node.additionalProperties;
      names.push(part);
    } else {
      break;
    }
  }
  return names.join(" › ");
}

/** スキーマの、いちばん上の項目を、順に並べる。 */
export function SchemaForm({
  schema,
  value,
  onChange,
  problems,
  lists = [],
}: {
  schema: Schema;
  value: Dict;
  onChange: (value: Dict) => void;
  problems: Problem[];
  /** 選べる値の一覧を付ける欄の位置（`/purchases/0/sku` の形）。 */
  lists?: readonly string[];
}) {
  return (
    <Lists.Provider value={lists}>
      <Properties schema={schema} value={value} onChange={onChange} path="" problems={problems} />
    </Lists.Provider>
  );
}

function Properties({
  schema,
  value,
  onChange,
  path,
  problems,
}: {
  schema: Schema;
  value: Dict;
  onChange: (value: Dict) => void;
  path: string;
  problems: Problem[];
}) {
  const set = (name: string, item: Value) => {
    const next = { ...value };
    if (item === undefined) delete next[name];
    else next[name] = item;
    // 選ぶと、ほかの項目の値が決まるもの（プロファイル）。その値を入れ直す。
    const presets = schema.properties?.[name]?.["x-presets"];
    if (presets && typeof item === "string" && presets[item]) {
      Object.assign(next, structuredClone(presets[item]));
    }
    onChange(next);
  };
  return (
    <>
      {Object.entries(schema.properties ?? {}).map(([name, node]) => (
        <Field
          key={name}
          schema={node}
          value={value[name]}
          onChange={(item) => set(name, item)}
          path={`${path}/${name}`}
          required={schema.required?.includes(name) ?? false}
          problems={problems}
        />
      ))}
    </>
  );
}

function Field(props: FieldProps) {
  const { schema } = props;
  if (schema.const !== undefined) return <Fixed {...props} />;
  if (schema.type === "object") {
    return typeof schema.additionalProperties === "object" ? (
      <Entries {...props} />
    ) : (
      <Group {...props} />
    );
  }
  if (schema.type === "boolean") return <Switch {...props} />;
  if (schema.type === "array") {
    return schema.items?.enum ? <Choices {...props} /> : <List {...props} />;
  }
  return <Single {...props} />;
}

/** 欄の名前、説明、直すところ。 */
function Labelled({
  schema,
  path,
  required,
  problems,
  children,
}: Pick<FieldProps, "schema" | "path" | "required" | "problems"> & { children: ReactNode }) {
  const id = fieldId(path);
  const found = problems.filter((problem) => problem.location === path);
  return (
    <div className="form__field" data-invalid={found.length > 0}>
      <label className="form__label" htmlFor={id}>
        {schema.title ?? path.split("/").pop()}
        <Mark required={required} />
      </label>
      {schema.description && (
        <p className="form__help" id={`${id}-help`}>
          {schema.description}
        </p>
      )}
      <Notes schema={schema} />
      {children}
      <Problems id={id} found={found} />
    </div>
  );
}

/** 切り替え項目（schemas/toggles.schema.json）の、有効にしたときに費用がかかるものと、選べない理由。 */
function Notes({ schema }: { schema: Schema }) {
  const text = useText(TEXT);
  return (
    <>
      {schema["x-cost"] && <p className="form__help">{text.cost(schema["x-cost"])}</p>}
      {schema["x-unavailable"] && (
        <p className="form__help">{text.unavailable(schema["x-unavailable"])}</p>
      )}
    </>
  );
}

function Mark({ required }: { required: boolean }) {
  const text = useText(TEXT);
  return required ? (
    <span className="form__mark form__mark--required">{text.required}</span>
  ) : (
    <span className="form__mark">{text.optional}</span>
  );
}

function Problems({ id, found }: { id: string; found: Problem[] }) {
  if (found.length === 0) return null;
  return (
    <p className="form__error" id={`${id}-error`}>
      {found.map((problem) => problem.message).join(" / ")}
    </p>
  );
}

/** 1 つの値。文字、数、選ぶもの。 */
function Single(props: FieldProps) {
  const { schema, path, required, problems } = props;
  return (
    <Labelled schema={schema} path={path} required={required} problems={problems}>
      <Control {...props} />
    </Labelled>
  );
}

/** 並びや対応の中の、1 つの値。名前は、その項目の見出し（「外す」の横）が持つ。 */
function Bare(props: FieldProps) {
  const id = fieldId(props.path);
  const found = props.problems.filter((problem) => problem.location === props.path);
  return (
    <div className="form__field" data-invalid={found.length > 0}>
      <Control {...props} />
      <Problems id={id} found={found} />
    </div>
  );
}

/** 入力欄そのもの。名前と説明は、呼び出した側が付ける。 */
function Control({ schema, value, onChange, path, required, problems }: FieldProps) {
  const labels = useText(TEXT);
  const id = fieldId(path);
  const listed = useContext(Lists).includes(path);
  const invalid = problems.some((problem) => problem.location === path);
  const described = [schema.description && `${id}-help`, invalid && `${id}-error`]
    .filter(Boolean)
    .join(" ");
  const common = {
    id,
    readOnly: schema.readOnly === true || undefined,
    "aria-invalid": invalid || undefined,
    "aria-describedby": described || undefined,
    "aria-required": required || undefined,
  };
  const text = (next: string) => onChange(next === "" ? undefined : next);

  let input: ReactNode;
  if (schema.enum) {
    input = (
      <select
        {...common}
        // 選ぶ欄には、読むだけの指定がない。変えられないものは、押せなくする。
        disabled={schema.readOnly === true}
        value={typeof value === "string" ? value : ""}
        onChange={(event) => text(event.target.value)}
      >
        <option value="">
          {schema.default === undefined ? labels.choose : labels.byDefault(String(schema.default))}
        </option>
        {schema.enum.map((option) => (
          <option key={option} value={option}>
            {schema["x-labels"]?.[option] ?? option}
          </option>
        ))}
      </select>
    );
  } else if (schema.type === "integer") {
    input = (
      <input
        {...common}
        type="number"
        inputMode="numeric"
        min={schema.minimum}
        max={schema.maximum}
        value={typeof value === "number" ? value : ""}
        onChange={(event) =>
          onChange(event.target.value === "" ? undefined : Number(event.target.value))
        }
      />
    );
  } else if (!schema.pattern && (schema.maxLength ?? 0) > 100) {
    // 長い文章は、複数行で書く。決まった形のある値（URL、DNS の名前）は、長くても 1 行。
    input = (
      <textarea
        {...common}
        rows={4}
        value={typeof value === "string" ? value : ""}
        onChange={(event) => text(event.target.value)}
      />
    );
  } else {
    input = (
      <input
        {...common}
        type={schema.pattern === DATE ? "date" : "text"}
        list={listed ? listId(path) : undefined}
        // 決まった形のある値（ID、名前、メールアドレス）は、勝手に直させない。
        autoCapitalize={schema.pattern ? "off" : undefined}
        autoCorrect={schema.pattern ? "off" : undefined}
        spellCheck={schema.pattern ? false : undefined}
        value={typeof value === "string" ? value : ""}
        onChange={(event) => text(event.target.value)}
      />
    );
  }
  return (
    <span className="form__input" data-kind={schema.type === "integer" ? "number" : undefined}>
      {input}
    </span>
  );
}

/** 決まった値。見せるだけ。 */
function Fixed({ schema, path }: FieldProps) {
  const text = useText(TEXT);
  return (
    <div className="form__field">
      <span className="form__label">{schema.title ?? path.split("/").pop()}</span>
      <p className="form__help">
        <span className="mono">{schema.const}</span>
        {text.fixed}
      </p>
    </div>
  );
}

/** する、しない。書いていなければ、既定の値。既定と同じなら、書かないでおく。 */
function Switch({ schema, value, onChange, path, problems }: FieldProps) {
  const id = fieldId(path);
  const usual = schema.default === true;
  const on = typeof value === "boolean" ? value : usual;
  const found = problems.filter((problem) => problem.location === path);
  return (
    <div className="form__field" data-invalid={found.length > 0}>
      <label className="form__check">
        <input
          id={id}
          type="checkbox"
          checked={on}
          // 選べない項目でも、いま有効なら、外せるようにする。
          disabled={schema.readOnly === true || (!!schema["x-unavailable"] && !on)}
          aria-describedby={schema.description ? `${id}-help` : undefined}
          onChange={(event) =>
            onChange(event.target.checked === usual ? undefined : event.target.checked)
          }
        />
        {schema.title ?? path.split("/").pop()}
      </label>
      {schema.description && (
        <p className="form__help" id={`${id}-help`}>
          {schema.description}
        </p>
      )}
      <Notes schema={schema} />
      <Problems id={id} found={found} />
    </div>
  );
}

/** いくつかの項目のまとまり。書かなくてもよいものは、「入れる」を選んでから書く。 */
function Group({ schema, value, onChange, path, required, problems }: FieldProps) {
  const id = fieldId(path);
  const found = problems.filter((problem) => problem.location === path);
  // 書くと必ず要る項目があるまとまりは、書くかどうかを、先に選ぶ。
  const optional = !required && (schema.required?.length ?? 0) > 0;
  const included = value !== undefined;
  // 選べないまとまりでも、いま書いてあるものは、外せるようにする。
  const closed = !!schema["x-unavailable"] && !included;
  return (
    <fieldset className="form__group" data-invalid={found.length > 0}>
      <legend className="form__legend">
        {optional ? (
          <label className="form__check">
            <input
              id={id}
              type="checkbox"
              checked={included}
              disabled={closed}
              onChange={(event) => onChange(event.target.checked ? {} : undefined)}
            />
            {schema.title ?? path.split("/").pop()}
          </label>
        ) : (
          <span id={id}>{schema.title ?? path.split("/").pop()}</span>
        )}
      </legend>
      {schema.description && <p className="form__help">{schema.description}</p>}
      <Notes schema={schema} />
      <Problems id={id} found={found} />
      {(!optional || included) && (
        <Properties
          schema={schema}
          value={(value as Dict | undefined) ?? {}}
          onChange={onChange}
          path={path}
          problems={problems}
        />
      )}
    </fieldset>
  );
}

/** 決まった中から、いくつか選ぶ。書かない（全体の既定に従う）と、1 つも選ばない（なし）は、別のこと。 */
function Choices({ schema, value, onChange, path, required, problems }: FieldProps) {
  const text = useText(TEXT);
  const id = fieldId(path);
  const found = problems.filter((problem) => problem.location === path);
  const chosen = Array.isArray(value) ? (value as string[]) : undefined;
  // 1 つ以上が要るものは、選ばなければ、書かないのと同じ。それ以外は、書くかどうかを、先に選ぶ。
  const asks = !required && !schema.minItems;
  const toggle = (option: string, on: boolean) => {
    const next = (schema.items?.enum ?? []).filter((item) =>
      item === option ? on : chosen?.includes(item),
    );
    onChange(next.length === 0 && !asks ? undefined : next);
  };
  return (
    <fieldset className="form__group" data-invalid={found.length > 0}>
      <legend className="form__legend">
        <span>{schema.title ?? path.split("/").pop()}</span>
        <Mark required={required} />
      </legend>
      {schema.description && <p className="form__help">{schema.description}</p>}
      {schema.items?.description && <p className="form__help">{schema.items.description}</p>}
      <Notes schema={schema} />
      <Problems id={id} found={found} />
      {asks && (
        <label className="form__check">
          <input
            id={id}
            type="checkbox"
            checked={chosen !== undefined}
            onChange={(event) => onChange(event.target.checked ? [] : undefined)}
          />
          {text.own}
        </label>
      )}
      {(!asks || chosen !== undefined) && (
        <ul className="form__choices">
          {(schema.items?.enum ?? []).map((option) => (
            <li key={option}>
              <label className="form__check">
                <input
                  type="checkbox"
                  checked={chosen?.includes(option) ?? false}
                  onChange={(event) => toggle(option, event.target.checked)}
                />
                <span className="mono">{option}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
    </fieldset>
  );
}

/** 同じ形のものを、いくつか並べる。足す、外す。 */
function List({ schema, value, onChange, path, required, problems }: FieldProps) {
  const text = useText(TEXT);
  const id = fieldId(path);
  const found = problems.filter((problem) => problem.location === path);
  const items = Array.isArray(value) ? (value as Value[]) : [];
  const item = schema.items ?? {};
  const title = schema.title ?? path.split("/").pop() ?? "";
  // 開いたときからある項目（払い出したサブネットなど）は、変えられない。外すことはできる。
  // 外しても、ほかの項目はそのまま並ぶので、項目そのもので見分ける。
  const [kept] = useState(() => new Set<Value>(schema["x-kept"] ? items : []));
  const fixed = readOnly(item);
  const replace = (index: number, next: Value) => {
    // 中身を消した欄も、並びには残す（外すのは、「外す」を押したとき）。
    onChange(
      items.map((current, at) =>
        at === index ? (next ?? (item.type === "object" ? {} : "")) : current,
      ),
    );
  };
  const remove = (index: number) => {
    const next = items.filter((_, at) => at !== index);
    onChange(next.length === 0 ? undefined : next);
  };
  return (
    <fieldset className="form__group" data-invalid={found.length > 0}>
      <legend className="form__legend">
        <span id={id}>{title}</span>
        <Mark required={required} />
      </legend>
      {schema.description && <p className="form__help">{schema.description}</p>}
      <Problems id={id} found={found} />
      {items.length === 0 && <p className="form__none">{text.none}</p>}
      <ol className="form__items">
        {items.map((current, index) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: 並びの中の位置が、そのものの名前（直すところも、位置で届く）
          <li key={index} className="form__item">
            <div className="form__item-head">
              {item.type === "object" ? (
                <span className="form__item-title">
                  {title} {index + 1}
                </span>
              ) : (
                <label className="form__item-title" htmlFor={fieldId(`${path}/${index}`)}>
                  {title} {index + 1}
                </label>
              )}
              <button
                type="button"
                className="button button--ghost"
                onClick={() => remove(index)}
                aria-label={text.removeItem(`${title} ${index + 1}`)}
              >
                <Trash2 size={14} aria-hidden="true" />
                {text.remove}
              </button>
            </div>
            {item.type === "object" ? (
              <Properties
                schema={kept.has(current) ? fixed : item}
                value={(current as Dict | undefined) ?? {}}
                onChange={(next) => replace(index, next)}
                path={`${path}/${index}`}
                problems={problems}
              />
            ) : (
              <Bare
                schema={item}
                value={current}
                onChange={(next) => replace(index, next)}
                path={`${path}/${index}`}
                required
                problems={problems}
              />
            )}
          </li>
        ))}
      </ol>
      <p>
        <button
          type="button"
          className="button button--ghost"
          onClick={() => onChange([...items, item.type === "object" ? {} : ""])}
        >
          <Plus size={14} aria-hidden="true" />
          {text.add(title)}
        </button>
      </p>
    </fieldset>
  );
}

/** 項目の中の欄を、すべて変えられないようにしたスキーマ。 */
function readOnly(schema: Schema): Schema {
  return {
    ...schema,
    properties: Object.fromEntries(
      Object.entries(schema.properties ?? {}).map(([name, node]) => [
        name,
        { ...node, readOnly: true },
      ]),
    ),
  };
}

/** 名前から値への対応（リージョン、タグ）。名前を決めて足す、外す。決まった項目があれば、先に並べる。 */
function Entries({ schema, value, onChange, path, required, problems }: FieldProps) {
  const text = useText(TEXT);
  const id = fieldId(path);
  const found = problems.filter((problem) => problem.location === path);
  const each = schema.additionalProperties as Schema;
  const entries = (value as Dict | undefined) ?? {};
  const fixed = schema.properties ?? {};
  const names = Object.keys(entries).filter((name) => !Object.hasOwn(fixed, name));
  const title = schema.title ?? path.split("/").pop() ?? "";
  const empty = each.type === "object" ? {} : "";
  const [name, setName] = useState("");
  const pattern = schema.propertyNames?.pattern;
  // `in` は、`toString` のような、どのオブジェクトにもある名前まで「ある」と答える。
  const taken = Object.hasOwn(entries, name);
  const usable = !taken && (!pattern || new RegExp(pattern).test(name));
  const set = (key: string, item: Value) => {
    const next = { ...entries };
    if (item === undefined) delete next[key];
    else next[key] = item;
    onChange(next);
  };
  const add = () => {
    if (name === "" || !usable) return;
    set(name, empty);
    setName("");
  };
  return (
    <fieldset className="form__group" data-invalid={found.length > 0}>
      <legend className="form__legend">
        <span id={id}>{title}</span>
        <Mark required={required} />
      </legend>
      {schema.description && <p className="form__help">{schema.description}</p>}
      <Problems id={id} found={found} />
      {Object.entries(fixed).map(([key, node]) => (
        <Field
          key={key}
          schema={node}
          value={entries[key]}
          onChange={(item) => set(key, item)}
          path={`${path}/${key}`}
          required={schema.required?.includes(key) ?? false}
          problems={problems}
        />
      ))}
      <ol className="form__items">
        {names.map((key) => (
          <li key={key} className="form__item">
            <div className="form__item-head">
              {each.type === "object" ? (
                <span className="form__item-title mono">{key}</span>
              ) : (
                <label className="form__item-title mono" htmlFor={fieldId(`${path}/${key}`)}>
                  {key}
                </label>
              )}
              <button
                type="button"
                className="button button--ghost"
                onClick={() => set(key, undefined)}
                aria-label={text.removeItem(key)}
              >
                <Trash2 size={14} aria-hidden="true" />
                {text.remove}
              </button>
            </div>
            {each.type === "object" ? (
              <>
                <Problems
                  id={fieldId(`${path}/${key}`)}
                  found={problems.filter((problem) => problem.location === `${path}/${key}`)}
                />
                <Properties
                  schema={each}
                  value={(entries[key] as Dict | undefined) ?? {}}
                  onChange={(next) => set(key, next)}
                  path={`${path}/${key}`}
                  problems={problems}
                />
              </>
            ) : (
              <Bare
                schema={each}
                value={entries[key]}
                // 中身を消した欄も、並びには残す（外すのは、「外す」を押したとき）。
                onChange={(next) => set(key, next ?? empty)}
                path={`${path}/${key}`}
                required
                problems={problems}
              />
            )}
          </li>
        ))}
      </ol>
      <div className="form__add" data-invalid={name !== "" && !usable}>
        <label className="form__label" htmlFor={`${id}-new`}>
          {text.newName(title)}
        </label>
        <span className="form__input">
          <input
            id={`${id}-new`}
            type="text"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            value={name}
            onChange={(event) => setName(event.target.value.trim())}
            onKeyDown={(event) => {
              // Enter で、申請ごと送ってしまわないようにする。
              if (event.key !== "Enter") return;
              event.preventDefault();
              add();
            }}
          />
        </span>
        <button
          type="button"
          className="button button--ghost"
          disabled={name === "" || !usable}
          onClick={add}
        >
          <Plus size={14} aria-hidden="true" />
          {text.add(title)}
        </button>
        {name !== "" && !usable && (
          <p className="form__error">{taken ? text.taken : text.malformed}</p>
        )}
      </div>
    </fieldset>
  );
}
