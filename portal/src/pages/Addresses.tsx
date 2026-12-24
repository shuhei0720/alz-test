// IP アドレスの管理。基盤が持つアドレスのプールの、使いみちと空き、割り当て済みの VNet、予約した範囲。
// 数字は、ネットワークの管理（AVNM）の IPAM が返したもの。画面では計算しない（位置の絵だけ、範囲から描く）。
import { Link } from "react-router";
import { type AddressView, type Allocated, type Pool, type Session, useAddresses } from "../api";
import { Callout } from "../components/Callout";
import { Tile } from "../components/Charts";
import { Empty, ErrorState, Loading } from "../components/States";
import { addressesIn, count, dateName, percent } from "../format";
import { defineText, useText } from "../i18n";

/** 英語の数え方（1 address / 2 addresses）。 */
function plural(value: string | number, one: string, many: string) {
  return `${value} ${value === 1 || value === "1" ? one : many}`;
}

const TEXT = defineText(
  {
    title: "IP アドレス",
    intro:
      "VNet のアドレスは、基盤が持つ「プール」から、重ならないように割り当てます。ここでは、プールごとの使いみちと空き、割り当て済みの VNet を確かめられます。数字は、Azure のネットワークの管理（IPAM）から読んでいます。",
    notDeployedTitle: "基盤がデプロイされていません",
    notDeployed: "アドレスの表示は、基盤がある間だけ使えます。",
    loading: "アドレスの使用量を読み込んでいます",
    noPools: "アドレスのプールが、まだありません",
    noPoolsNote: "基盤のネットワークをデプロイすると、表示されます。",
    room: "払い出しに使える空き",
    roomNote:
      "新しい VNet は、リージョンごとの払い出し用のプールから取ります。いちばん大きい空きより大きな VNet は、払い出せません。",
    regions: "リージョンごとの空き",
    addresses: (count: string) => `${count} 個`,
    full: "空きがありません",
    largest: (length: number, count: string) => `いちばん大きい空きは /${length}（${count} 個）`,
    request: "VNet の払い出しを申請する",
    pools: "プール",
    poolsNote:
      "上のプールを、下のプールに分けています。帯は、プールの範囲の中の位置です。色の付いたところが、使っている範囲です。",
    allocations: (count: number) => `割り当て済みの VNet（${count} 件）`,
    allAllocations: "すべての割り当てです。",
    yourAllocations: "基盤の VNet（ハブ）と、あなたが見られるサブスクリプションの VNet です。",
    noAllocations: "割り当て済みの VNet はありません",
    allocationsCaption: "割り当て済みの VNet",
    vnet: "VNet",
    subscription: "サブスクリプション",
    range: "範囲",
    count: "アドレスの数",
    pool: "プール",
    since: "割り当てた日",
    hidden: (count: number) =>
      `ほかに、あなたが見られないサブスクリプションへの割り当てが ${count} 件あります。`,
    reservations: (count: number) => `予約した範囲（${count} 件）`,
    reservationsNote:
      "Azure の外（オンプレミスなど）で使っている範囲です。VNet の払い出しには使いません。",
    noReservations: "予約した範囲は、ありません。",
    reserve: {
      before: "範囲を予約する、予約を外すときは、",
      link: "アドレスの予約と解放",
      after: "を申請します。",
    },
    reservationsCaption: "予約した範囲",
    name: "名前",
    purpose: "使いみち",
    numbers: (
      total: string,
      taken: string,
      used: string,
      split: boolean,
      available: string,
      largest: number | null,
    ) =>
      `${total} 個のうち、${taken} 個（${used}）を${split ? "下のプールに分けています" : "使っています"}。空きは ${available} 個${largest === null ? "" : `、いちばん大きい空きは /${largest}`}。`,
    free: (count: number) => `空いている範囲（${count} 個）`,
    azureName: "Azure での名前:",
    used: (ratio: string) => `範囲の ${ratio} を使っています`,
    taken: (from: string, to: string, count: string) => `${from} 〜 ${to}（${count} 個）`,
  },
  {
    title: "IP addresses",
    intro:
      'VNet addresses are allocated from the platform\'s "pools" so that they never overlap. Here you can check what each pool is for, how much is free, and which VNets have addresses. The numbers come from IP address management (IPAM) in Azure Virtual Network Manager.',
    notDeployedTitle: "The platform is not deployed",
    notDeployed: "Addresses can be shown only while the platform exists.",
    loading: "Loading address usage",
    noPools: "There are no address pools yet",
    noPoolsNote: "They show up when the platform network is deployed.",
    room: "Free space for vending",
    roomNote:
      "New VNets take their addresses from the vending pool of each region. A VNet larger than the largest free range cannot be vended.",
    regions: "Free space by region",
    addresses: (count: string) => plural(count, "address", "addresses"),
    full: "No free space",
    largest: (length: number, count: string) =>
      `The largest free range is /${length} (${plural(count, "address", "addresses")})`,
    request: "Request VNet vending",
    pools: "Pools",
    poolsNote:
      "Each pool is split into the pools below it. The bar shows positions within the pool's ranges. The colored parts are in use.",
    allocations: (count: number) => `Allocated VNets (${count})`,
    allAllocations: "All allocations.",
    yourAllocations: "The platform VNets (hubs) and the VNets of subscriptions you can see.",
    noAllocations: "No VNets are allocated",
    allocationsCaption: "Allocated VNets",
    vnet: "VNet",
    subscription: "Subscription",
    range: "Ranges",
    count: "Addresses",
    pool: "Pool",
    since: "Allocated on",
    hidden: (count: number) =>
      count === 1
        ? "1 more allocation belongs to a subscription you cannot see."
        : `${count} more allocations belong to subscriptions you cannot see.`,
    reservations: (count: number) => `Reserved ranges (${count})`,
    reservationsNote:
      "Ranges used outside Azure (on premises, for example). They are not used for VNet vending.",
    noReservations: "There are no reserved ranges.",
    reserve: {
      before: "To reserve a range or release a reservation, request ",
      link: "address reservation and release",
      after: ".",
    },
    reservationsCaption: "Reserved ranges",
    name: "Name",
    purpose: "Purpose",
    numbers: (
      total: string,
      taken: string,
      used: string,
      split: boolean,
      available: string,
      largest: number | null,
    ) =>
      `${taken} of ${plural(total, "address", "addresses")} (${used}) ${split ? "are split into the pools below" : "are in use"}. ${available} free${largest === null ? "" : `, and the largest free range is /${largest}`}.`,
    free: (count: number) => `Free ranges (${count})`,
    azureName: "Name in Azure:",
    used: (ratio: string) => `${ratio} of the range is in use`,
    taken: (from: string, to: string, count: string) =>
      `${from} – ${to} (${plural(count, "address", "addresses")})`,
  },
);

export function AddressesPage({ session }: { session: Session }) {
  const text = useText(TEXT);
  const { deployed } = session.platform;
  const addresses = useAddresses(deployed);
  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{text.intro}</p>
        </div>
      </header>
      {!deployed ? (
        <Callout tone="warn" title={text.notDeployedTitle}>
          <p>{text.notDeployed}</p>
        </Callout>
      ) : addresses.isPending ? (
        <Loading label={text.loading} />
      ) : addresses.isLoadingError ? (
        <ErrorState error={addresses.error} onRetry={() => addresses.refetch()} />
      ) : addresses.data.pools.length === 0 ? (
        <Empty title={text.noPools}>
          <p>{text.noPoolsNote}</p>
        </Empty>
      ) : (
        <View view={addresses.data} admin={session.user.admin} />
      )}
    </>
  );
}

function View({ view, admin }: { view: AddressView; admin: boolean }) {
  const text = useText(TEXT);
  const top = view.pools.filter((pool) => !pool.parent);
  return (
    <>
      <section className="entry" aria-labelledby="room-title">
        <h2 className="entry__title" id="room-title">
          {text.room}
        </h2>
        <p className="entry__note">{text.roomNote}</p>
        <div className="entry__body">
          <ul className="tiles" aria-label={text.regions}>
            {Object.entries(view.regions).map(([region, room]) => (
              <li key={region}>
                <Tile label={region} value={text.addresses(count(room.available))}>
                  {room.largest === null
                    ? text.full
                    : text.largest(room.largest, count(addressesIn(room.largest)))}
                </Tile>
              </li>
            ))}
          </ul>
          <p className="entry__foot">
            <Link to="/requests/new">{text.request}</Link>
          </p>
        </div>
      </section>

      <section className="entry" aria-labelledby="pools-title">
        <h2 className="entry__title" id="pools-title">
          {text.pools}
        </h2>
        <p className="entry__note">{text.poolsNote}</p>
        <div className="entry__body">
          <ul className="pools">
            {top.map((pool) => (
              <PoolItem key={pool.name} pool={pool} pools={view.pools} />
            ))}
          </ul>
        </div>
      </section>

      <section className="entry" aria-labelledby="allocations-title">
        <h2 className="entry__title" id="allocations-title">
          {text.allocations(view.allocations.length)}
        </h2>
        <p className="entry__note">{admin ? text.allAllocations : text.yourAllocations}</p>
        <div className="entry__body">
          {view.allocations.length === 0 ? (
            <Empty title={text.noAllocations} />
          ) : (
            <table className="plain stack">
              <caption className="visually-hidden">{text.allocationsCaption}</caption>
              <thead>
                <tr>
                  <th scope="col">{text.vnet}</th>
                  <th scope="col">{text.subscription}</th>
                  <th scope="col">{text.range}</th>
                  <th scope="col">{text.count}</th>
                  <th scope="col">{text.pool}</th>
                  <th scope="col">{text.since}</th>
                </tr>
              </thead>
              <tbody>
                {view.allocations.map((item) => (
                  <tr key={item.id}>
                    <th scope="row">{item.name}</th>
                    <td data-label={text.subscription}>{item.subscription}</td>
                    <td data-label={text.range}>
                      <Ranges prefixes={item.prefixes} />
                    </td>
                    <td data-label={text.count}>{text.addresses(count(item.addresses))}</td>
                    <td data-label={text.pool}>{describe(view.pools, item.pool)}</td>
                    <td data-label={text.since}>{dateName(item.since)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {view.hidden > 0 && <p className="entry__note">{text.hidden(view.hidden)}</p>}
        </div>
      </section>

      <section className="entry" aria-labelledby="reservations-title">
        <h2 className="entry__title" id="reservations-title">
          {text.reservations(view.reservations.length)}
        </h2>
        <p className="entry__note">{text.reservationsNote}</p>
        <div className="entry__body">
          {view.reservations.length === 0 ? (
            <p>{text.noReservations}</p>
          ) : (
            <Reservations items={view.reservations} pools={view.pools} />
          )}
          <p>
            {text.reserve.before}
            <Link to="/requests/new/reservation">{text.reserve.link}</Link>
            {text.reserve.after}
          </p>
        </div>
      </section>
    </>
  );
}

function Reservations({ items, pools }: { items: Allocated[]; pools: Pool[] }) {
  const text = useText(TEXT);
  return (
    <table className="plain stack">
      <caption className="visually-hidden">{text.reservationsCaption}</caption>
      <thead>
        <tr>
          <th scope="col">{text.name}</th>
          <th scope="col">{text.purpose}</th>
          <th scope="col">{text.range}</th>
          <th scope="col">{text.count}</th>
          <th scope="col">{text.pool}</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item) => (
          <tr key={item.id}>
            <th scope="row" className="plain__wrap">
              {item.name}
            </th>
            <td data-label={text.purpose}>{item.description || "—"}</td>
            <td data-label={text.range}>
              <Ranges prefixes={item.prefixes} />
            </td>
            <td data-label={text.count}>{text.addresses(count(item.addresses))}</td>
            <td data-label={text.pool}>{describe(pools, item.pool)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** プール 1 つ。下のプールは、中に入れ子で並べる。 */
function PoolItem({ pool, pools }: { pool: Pool; pools: Pool[] }) {
  const text = useText(TEXT);
  const children = pools.filter((other) => other.parent === pool.name);
  const taken = pool.total - pool.available;
  const used = pool.total > 0 ? taken / pool.total : 0;
  const numbers = text.numbers(
    count(pool.total),
    count(taken),
    percent(used),
    children.length > 0,
    count(pool.available),
    pool.largest,
  );
  return (
    <li className="pool">
      <div className="pool__head">
        <h3 className="pool__title">{pool.description || pool.name}</h3>
        <Ranges prefixes={pool.prefixes} />
      </div>
      <AddressMap pool={pool} used={used} />
      <p className="pool__numbers">{numbers}</p>
      {pool.free.length > 0 && (
        <details className="pool__free">
          <summary>{text.free(pool.free.length)}</summary>
          <ul className="ranges">
            {pool.free.map((prefix) => (
              <li key={prefix}>
                <code>{prefix}</code>
                <span>{text.addresses(count(size(prefix)))}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      <p className="pool__name">
        {text.azureName} <code>{pool.name}</code>
      </p>
      {children.length > 0 && (
        <ul className="pools">
          {children.map((child) => (
            <PoolItem key={child.name} pool={child} pools={pools} />
          ))}
        </ul>
      )}
    </li>
  );
}

function Ranges({ prefixes }: { prefixes: string[] }) {
  return (
    <span className="range-list">
      {prefixes.map((prefix) => (
        <code key={prefix}>{prefix}</code>
      ))}
    </span>
  );
}

/** プールの呼び名。なければ、Azure での名前。 */
function describe(pools: Pool[], name: string) {
  return pools.find((pool) => pool.name === name)?.description || name;
}

type Block = { start: number; size: number };

/** IPv4 の範囲（10.0.0.0/16 の形）を、始まりの番号と、アドレスの数にする。IPv4 でなければ null。 */
function block(prefix: string): Block | null {
  const found = /^(\d+)\.(\d+)\.(\d+)\.(\d+)\/(\d+)$/.exec(prefix);
  if (!found) return null;
  const [a, b, c, d, length] = found.slice(1).map(Number) as [
    number,
    number,
    number,
    number,
    number,
  ];
  return { start: ((a * 256 + b) * 256 + c) * 256 + d, size: addressesIn(length) };
}

function size(prefix: string) {
  return block(prefix)?.size ?? 0;
}

function address(value: number) {
  return [24, 16, 8, 0].map((shift) => Math.floor(value / 2 ** shift) % 256).join(".");
}

/** 範囲の中で、空きでないところ（使っている範囲）。続いているものは、1 つにまとめる。 */
function taken(space: Block, free: Block[]): Block[] {
  const end = space.start + space.size;
  const inside = free
    .filter((item) => item.start >= space.start && item.start + item.size <= end)
    .sort((one, other) => one.start - other.start);
  const found: Block[] = [];
  let at = space.start;
  for (const item of inside) {
    if (item.start > at) found.push({ start: at, size: item.start - at });
    at = item.start + item.size;
  }
  if (at < end) found.push({ start: at, size: end - at });
  return found;
}

/** プールの範囲の中の、使っているところの位置。色は 1 つ。数字は、下の文と表にある。 */
function AddressMap({ pool, used }: { pool: Pool; used: number }) {
  const text = useText(TEXT);
  const spaces = pool.prefixes.map(block);
  const free = pool.free.map(block).filter((item): item is Block => item !== null);
  // IPv4 でない範囲は、位置を描かない（数字は、下の文にある）。
  if (spaces.some((space) => space === null)) return null;
  return (
    <span className="address-map" role="img" aria-label={text.used(percent(used))}>
      {(spaces as Block[]).map((space) => (
        <span key={space.start} className="address-map__space" style={{ flexGrow: space.size }}>
          {taken(space, free).map((item) => (
            <i
              key={item.start}
              className="address-map__taken"
              title={text.taken(
                address(item.start),
                address(item.start + item.size - 1),
                count(item.size),
              )}
              style={{
                left: `${((item.start - space.start) / space.size) * 100}%`,
                width: `${(item.size / space.size) * 100}%`,
              }}
            />
          ))}
        </span>
      ))}
    </span>
  );
}
