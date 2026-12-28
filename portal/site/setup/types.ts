// 作業（src/alzsetup/session.py）が返す形。

export type StepState = "waiting" | "running" | "done" | "failed";

export type StepName = "access" | "seed" | "key" | "restore" | "commit" | "pipelines" | "portal";

export type RunView = {
  state: StepState;
  steps: {
    name: StepName;
    state: StepState;
    count: number;
    latest: string;
    /** サインインした人に、開いてもらう URL（`main` が保護されているときの PR）。 */
    ask: string;
    error: { ja: string; en: string } | null;
  }[];
  workflows: { name: string; url: string; done: boolean; ok: boolean }[];
  portal_url: string;
  /** 作業の間の権限を外せず、残っている。 */
  held: boolean;
};

/** 作業の、いまの状態。 */
export type WorkState = {
  /** GitHub App の鍵を受け取っている。 */
  connected: boolean;
  /** この作業の、GitHub の画面。 */
  run_url: string;
  /** 設定が、もうこのリポジトリのものになっている（やり直し）。 */
  own: boolean;
  signin: {
    prompt: { url: string; code: string } | null;
    /** 選んでもらうテナント。2 つ以上あるときだけ。 */
    tenants: { id: string; name: string }[];
    problem: "" | "tenant" | "unknown" | "person";
    /** いまのコードが 2 回目のサインインのものなら、そのテナントの名前。 */
    again: string;
  };
  person: { name: string; account: string; tenant: string } | null;
  run: RunView | null;
};

export type Role = "control_plane" | "management" | "connectivity" | "security";

export type Answers = {
  root_id: string;
  root_display_name: string;
  subscriptions: Record<Role, string>;
  regions: { name: string; address_space: string }[];
  contacts: string[];
  budgets: Record<Role, number>;
  /** 空は「使わない」。`null` は、まだ選んでいない。 */
  user_domain: string | null;
  billing_scope: string | null;
};

export type Options = {
  subscriptions: { id: string; name: string }[];
  regions: { name: string; display_name: string; paired: string; primary: boolean }[];
  billing_scopes: { id: string; name: string }[];
  domains: string[];
  /** このテナントにもうある、ほかの基盤の、リソースの名前の先頭。 */
  installed: string[];
  answers: Answers;
};

/** 直すところ。`field` は入力欄の名前（分からなければ空）。 */
export type Fault = { field: string; message: string };
