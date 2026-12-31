---
id: DES-002
title: 詳細設計書（常設部分の土台）
status: approved
updated: 2026-12-31
---

# 詳細設計書（常設部分の土台）

state の置き場所、CI 用の ID、パイプラインの設計。全体の方式は
[DES-001](DES-001-architecture.md)、常設部分を基盤の外に置く理由は
[ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.md) にある。

## 1. 構成

```mermaid
flowchart TB
  subgraph GH[GitHub Actions]
    E1[環境 plan]
    E2[環境 bootstrap]
    E3[環境 governance]
  end
  subgraph CP[常設部分のサブスクリプション / rg-alz-control-jpe]
    I1[id-alz-cicd-plan]
    I2[id-alz-cicd-bootstrap]
    I3[id-alz-cicd-governance]
    ST[(state 用ストレージ<br>tfstate-スタック名)]
  end
  subgraph AZ[テナント]
    ROOT[テナントルート]
    ALZ[alz / alz-canary<br>基盤の置き場所]
    SUB[基盤用サブスクリプション]
  end
  E1 -. OIDC .-> I1
  E2 -. OIDC .-> I2
  E3 -. OIDC .-> I3
  I1 -- 読み取り --> ROOT
  I1 -- 読み取り --> ST
  I2 -- ID と state の置き場所を作る<br>ロールを割り当てる --> CP
  I2 -- 管理グループの階層 --> ALZ
  I2 -- 配置 --> SUB
  I3 -- ポリシー --> ALZ
```

作る主体は 2 つある。

| 主体 | 作るもの | 実行する人 |
|:--|:--|:--|
| 種まき（[初期設定の画面](../adr/ADR-0051-setup-from-the-introduction-page.md)か、`uv run alzkit seed apply`） | リソースグループ、state 用ストレージと、それを削除させないポリシー、`bootstrap` の state コンテナー、ID `plan`・`bootstrap`・`directory`・`management`・`vending` と GitHub への信頼、ポータルの ID、最上位の管理グループ、管理グループの設定、最上位の管理グループへのリソースプロバイダー（`Microsoft.Network`）の登録、基盤用サブスクリプションの最上位の管理グループへの移動、`plan` と `bootstrap` へのロール割り当て、`management` への Entra ID の診断設定を変える権限、`vending` への請求のロールと、請求先の控え（サブスクリプションを新しく作るとき。リソースグループのタグ）、テナントの既定の利用者の権限（グループやアプリの登録などを、利用者に作らせない）、自動で付いた Microsoft クラウド セキュリティ ベンチマークの割り当ての削除、前の基盤が残した削除済みのアプリの登録の完全な削除、ポータルの置き場所とサインイン用のアプリ登録、ポータルの記録を置くテーブルと、そのストレージを削除させないポリシー、GitHub App の鍵を置くキーコンテナーと、その鍵の取り込みと署名だけができるロール、定期通知のメールを送ることだけができるロール（[DES-007](DES-007-portal.md) の 12 章）、エージェントの置き場所（Foundry のリソース）と、共通と基盤管理者用のプロジェクト、その ID の権限、ARM MCP サーバーのサービスプリンシパル、払い出しのスタックとポータルのスタックがエージェントの部品を作るためのロール 2 つ（[ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.md)） | 人（テナントルートの所有者で、グローバル管理者）。最初の 1 回と、種まきの内容を変えたとき |
| `bootstrap` スタック | 残りのスタックの state コンテナー、残りの ID と GitHub への信頼、専用のロール、それらの ID とポータルの ID へのロール割り当て、常設部分のサブスクリプションの予算 | パイプライン |

種まきは Terraform を使わない。Terraform の state を置く場所そのものを作るため。
あるべき姿と実際の値を比べ、違うところだけを作成・更新・削除する。何度実行しても結果は同じになる。

## 2. 名前

名前は設定から決まる。Terraform（`modules/config`）と Python（`alzkit.naming`）の両方に同じ規則があり、
テストが一致を確かめる。スタックは、ほかのスタックの state を読まずに、名前から ID を組み立てる。

| もの | 名前 | 例 |
|:--|:--|:--|
| リソースグループ | `rg-<root_id>-control-<主リージョンの短縮名>` | `rg-alz-control-jpe` |
| state 用ストレージ | `st<root_id>tf<サブスクリプション ID の SHA-256 の先頭 8 文字>` | `stalztf3303f939` |
| state コンテナー | `tfstate-<スタック名>` | `tfstate-policy` |
| CI 用の ID | `id-<root_id>-cicd-<名前>` | `id-alz-cicd-governance` |
| GitHub の環境 | CI 用の ID の `<名前>` と同じ | `governance` |
| 最上位の管理グループ | `<root_id>`、`<root_id>-canary` | `alz`、`alz-canary` |

## 3. state 用ストレージ

| 設定 | 値 | 理由 |
|:--|:--|:--|
| 冗長性 | GZRS | ゾーン障害とリージョン障害の両方で state を失わない |
| アクセスキー | 無効 | Entra ID の認証だけを通す。キーや SAS が漏れる経路をなくす |
| 匿名アクセス | 無効 | |
| TLS | 1.2 以上、HTTPS のみ | |
| 公開の接続口 | 有効 | GitHub がホストするランナーから読み書きする。守りは Entra ID の認証と権限 |
| バージョン管理 | 有効 | 上書きされた state を戻せる |
| 論理削除 | Blob とコンテナーとも 30 日 | 削除された state を戻せる |
| 削除の拒否 | ポリシー（効果は DenyAction） | ストレージごと消す誤操作を止める。リソースグループごと消す操作も拒否する |

state はスタックごとにコンテナーを分ける。state のロックは Blob のリースで行われる。

削除から守るのに、削除ロック（CanNotDelete）は使わない。ロックは、ストレージアカウントの下にあるもの
（コンテナー、コンテナーへのロール割り当て）の削除も止める。スタックや ID を減らす変更を、
パイプラインが apply できなくなる（[ADR-0022](../adr/ADR-0022-state-storage-protected-by-policy.md)）。

| もの | 名前 | 置き場所 |
|:--|:--|:--|
| ポリシー定義 | `<root_id>-deny-storage-delete` | 常設部分のサブスクリプション |
| ポリシーの割り当て | `deny-state-storage-delete` | 常設部分のリソースグループ。対象は state 用ストレージの名前で指定する |

定義も割り当ても、種まきが作る。CI 用の ID は、ポリシーを変更する権限を常設部分に持たないので、
パイプラインからこの守りを外せない。

| 操作 | 結果 |
|:--|:--|
| state 用ストレージの削除 | 拒否 |
| 常設部分のリソースグループの削除 | 拒否 |
| コンテナーの削除、コンテナーへのロール割り当ての削除 | できる。コンテナーは、削除から 30 日以内なら戻せる |

## 4. ID と権限

どの ID もシークレットを持たない。GitHub Actions がジョブに発行する OIDC トークンを、
Entra ID がマネージド ID のトークンに交換する。信頼する相手は、ID ごとに 1 つだけ。

```text
issuer:   https://token.actions.githubusercontent.com
subject:  repo:<所有者>@<所有者の ID>/<リポジトリ>@<リポジトリの ID>:environment:<環境名>
```

subject に所有者とリポジトリの ID を含むので、名前を取り直した別のリポジトリは同じ subject を名乗れない。

変更用の ID（`plan` のほかのすべて）は、さらに、`main` の内容で動く apply のジョブだけを信頼する
（[ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.md)）。ブランチに置いたコードやワークフローからは、
使えない。条件は、次の 3 つがすべて完全に一致すること。

```text
sub:              上の subject
repository_id:    <リポジトリの ID>
job_workflow_ref: <所有者>/<リポジトリ>/.github/workflows/terraform.yaml@refs/heads/main
```

| ID | 信頼する相手 | 使える場所 |
|:--|:--|:--|
| `plan`（読み取りだけ） | 環境 `plan` のジョブ | `main`、PR（フォークと Dependabot のものを除く） |
| そのほか（変更用） | 環境が ID の名前と同じで、`main` の `terraform.yaml` の apply のジョブ | `main` だけ |
| `portal`（上に加えて） | 環境 `portal` で、`main` の `agents.yaml` の評価のジョブ（資格情報 `github-agents`） | `main` だけ |

| ID | 権限 | 範囲 | 条件 |
|:--|:--|:--|:--|
| plan | 閲覧者 | テナントルートの管理グループ、Entra ID の診断設定（`/providers/Microsoft.aadiam`） | |
| plan | ストレージ BLOB データ閲覧者 | state 用ストレージ | |
| bootstrap | マネージド ID 共同作成者 | 常設部分のリソースグループ | |
| bootstrap | ストレージ BLOB データ共同作成者 | state 用ストレージ | |
| bootstrap | ロールベースのアクセス制御の管理者 | `alz-canary`、常設部分のサブスクリプション | 割り当て先はサービスプリンシパルだけ |
| bootstrap | コスト管理の共同作成者 | 常設部分のサブスクリプション | 常設部分の予算を作る（基盤を削除しても残す） |
| bootstrap | 管理グループ共同作成者 | `alz`、`alz-canary` | |
| bootstrap | ユーザー アクセス管理者 | `alz` | なし。サブスクリプションを管理グループの間で動かすために要る |
| bootstrap | 所有者 | 自分が作った管理グループ（`alz`・`alz-canary` の下） | なし。Azure が自動で割り当てる。基盤を削除すると消える |
| governance | リソース ポリシー共同作成者 | `alz`、`alz-canary` | |
| governance | ロールベースのアクセス制御の管理者 | `alz`、`alz-canary` | 下の 3 つをすべて満たす割り当てだけ |
| governance | ストレージ BLOB データ共同作成者 | `tfstate-policy-canary`、`tfstate-policy` | |
| management | 所有者 | 管理用、セキュリティ用のサブスクリプション | なし。Defender for Cloud の「機密データの検出」を有効にするのに、ロールを割り当てる権限が要る（[ADR-0016](../adr/ADR-0016-defender-for-cloud.md)） |
| management | コスト管理の共同作成者 | 接続用のサブスクリプション（ID 用があれば、それも） | |
| management | 監視の共同作成者 | `alz` | 管理グループの診断設定のため |
| management | 共同作成者 | Entra ID の診断設定（`/providers/Microsoft.aadiam`） | Entra ID のログを送る設定を、`management` スタックが持つため。種まきが与える。監視の共同作成者では断られる（2026-12-23、実環境）。この範囲にあるのは、Entra ID のログを送る設定だけで、ユーザーやグループは変えられない |
| vending | サブスクリプションの作成者（請求のロール） | 請求先（請求書セクションか登録アカウント） | サブスクリプションを新しく作るときだけ。種まきが与える（[DES-006](DES-006-vending.md) の 4 章） |
| management | ストレージ BLOB データ共同作成者 | `tfstate-log-archive`、`tfstate-management` | |
| connectivity | 所有者 | 接続用のサブスクリプション | なし。理由は management と同じ。カスタムの Private DNS ゾーンの置き場所で、vending に権限を渡すのにも使う（[ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.md)） |
| connectivity | 閲覧者 | vending の ID（`id-alz-cicd-vending`） | 上の割り当てのため、オブジェクト ID を読む |
| connectivity | `alz-network-manager-scope`（このスタックが作るロール） | `alz` | 操作は「仮想ネットワークへの書き込み」だけ。下の説明 |
| connectivity | `alz-log-destination`（このスタックが作るロール） | 管理用とセキュリティ用のサブスクリプション | 操作は 2 個。アクティビティログの送り先に、運用ログと Sentinel のワークスペースを指定する。ログは読めない |
| connectivity | `alz-flow-log-destination`（このスタックが作るロール） | 管理用のサブスクリプション | 操作は 4 個（Traffic Analytics が有効なときは 10 個）。VNet のフローログの書き込み先に、運用ログのリソースグループのストレージを指定する。ストレージは共有キーを禁止しているので、データには触れない。Traffic Analytics が有効なときは、Azure がワークスペースのリソースグループに作るデータ収集ルールとエンドポイントの作成・削除もできる（[ADR-0041](../adr/ADR-0041-flow-logs.md)） |
| connectivity | ストレージ BLOB データ共同作成者 | `tfstate-connectivity` | |
| vending | 管理グループ共同作成者 | `alz` | サブスクリプションを、管理グループの間で動かすため |
| vending | `alz-policy-exemption`（このスタックが作るロール） | `alz` | 操作は 3 個。ポリシーの割り当てとイニシアティブを読み、割り当てを適用除外の対象に指定する（[DES-003](DES-003-governance.md) の 3.8） |
| vending | `alz-vending-network`（このスタックが作るロール） | 接続用のサブスクリプション | 操作は 32 個。プールからの割り当て、ネットワークグループの所属、DNS のリンク（Private DNS ゾーンと転送ルールセット）、プライベートエンドポイントの名前の登録、ハブの VNet をリンクの相手にする、ハブ側のピアリングの同期、ファイアウォールの経路とルール、DDoS 保護プランへの参加（[DES-006](DES-006-vending.md) の 10 章） |
| vending | `alz-vending-dns`（このスタックが作るロール） | カスタムの Private DNS ゾーンの置き場所（`rg-alz-dns-custom-jpe`） | 操作は 9 個。ゾーンとリンクの作成・変更・削除。connectivity が与える（[DES-005](DES-005-network.md) の 6.2） |
| vending | ロールベースのアクセス制御の管理者 | 同上 | 割り当てられるのは `alz-dns-records` と閲覧者だけ（条件）。使う人に、自分のゾーンのレコードを登録させるため。connectivity が与える |
| vending | `alz-log-destination`（このスタックが作るロール） | 管理用とセキュリティ用のサブスクリプション | 同上 |
| vending | `alz-flow-log-destination`（このスタックが作るロール） | 管理用のサブスクリプション | 同上 |
| vending | `alz-agent-projects`（種まきが作るロール） | エージェントの置き場所（Foundry のリソース） | 操作は 7 個。払い出しごとのエージェントのプロジェクトと、ARM MCP サーバーへの接続を作る・消す。モデルを呼ぶ操作も、ロールを割り当てる操作もない。プロジェクトの ID に、払い出したサブスクリプションの閲覧者を付けるのは、所有者の権限で行う（[ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.md)） |
| vending | ストレージ BLOB データ共同作成者 | `tfstate-landing-zones` | |
| vending | 所有者 | 払い出したサブスクリプション | このスタックは与えない。新しく作ったものは作成者として得る。既存のものは、人が割り当てる |
| vending | 閲覧者 | 常設部分のリソースグループ | 購入のあるサブスクリプションに購入用の ID（`id-alz-cicd-purchasing`）のロールを付けるため、オブジェクト ID を読む。新しいサブスクリプションの請求先も、ここのタグから読む（種まきが控える） |
| purchasing | 予約の購入者 | 購入のある払い出しのサブスクリプション | このスタックは与えない。払い出しのスタックが、購入のあるサブスクリプションにだけ直接付ける（上の階層から受け継いだロールでは、Azure が買わせない。[ADR-0037](../adr/ADR-0037-reservation-purchases.md)） |
| purchasing | ストレージ BLOB データ共同作成者 | `tfstate-purchases` | |
| directory | 閲覧者 | 自分（`id-alz-cicd-directory`）と、ポータルの ID（`id-alz-portal`） | チームのグループの所有者にするため、2 つの ID のオブジェクト ID を読む。directory は種まきが作る |
| directory | ストレージ BLOB データ共同作成者 | `tfstate-entra` | |
| portal | Container Apps 共同作成者 | ポータルのリソースグループ | Container App と、そのサインインの設定を作る・変える |
| portal | Container Apps ジョブ共同作成者 | ポータルのリソースグループ | 定期通知のジョブを作る・変える |
| portal | Communication and Email Service Owner | ポータルのリソースグループ | 定期通知をメールでも送る設定のとき、メールの送信元と送信の窓口（Communication Services）を作る・変える・消す |
| portal | マネージド ID オペレーター | ポータルの ID（`id-alz-portal`） | Container App に、この ID を持たせるため |
| portal | ストレージ BLOB データ共同作成者 | ポータルの配布物のコンテナー（`releases`）、`tfstate-portal` | |
| portal | `alz-agent-models`（種まきが作るロール） | エージェントの置き場所 | 操作は 7 個。エージェントのモデルとコンテンツフィルターを置く・変える・消す。リソースの設定を変える操作も、ロールを割り当てる操作もない |
| portal | Foundry User | エージェントの置き場所 | ポータルを配る前に、エージェントを評価する（評価用の版を作り、呼び出す）。PR では使わない（`main` の内容で動くジョブだけ） |
| ポータルの ID（`id-alz-portal`） | 閲覧者 | `alz` | 基盤と、払い出したサブスクリプションを読む。GitHub Actions からは使えない（信頼を作らない） |
| ポータルの ID（`id-alz-portal`） | Cost Management 閲覧者 | 常設部分用のサブスクリプション | 階層の外にあるので、費用だけを読めるようにする。基盤の費用の配賦に入れるため（[ADR-0015](../adr/ADR-0015-platform-cost-allocation.md)） |
| ポータルの ID（`id-alz-portal`） | `alz-portal-addresses`（`bootstrap` スタックが作るロール） | 接続用のサブスクリプション | 操作は 2 個。アドレスのプールの使用量と、プールに結び付いたリソース（VNet と予約）を読む。閲覧者のロールには入らない操作。アドレスを割り当てる操作も、プールを変える操作もない（[DES-007](DES-007-portal.md) 9.3） |
| ポータルの ID（`id-alz-portal`） | ストレージ BLOB データ閲覧者 | ポータルの配布物のコンテナー（`releases`） | |
| ポータルの ID（`id-alz-portal`） | ストレージ テーブル データ共同作成者 | ポータルの記録のテーブル（`records`） | 申請と、操作の記録を書く |
| ポータルの ID（`id-alz-portal`） | `alz-portal-signing`（種まきが作るロール） | ポータルのキーコンテナー | 操作は 3 個。GitHub App の鍵を取り込み、公開の部分と札を読み、署名を依頼する。鍵を取り出す操作も、消す操作もない |
| ポータルの ID（`id-alz-portal`） | Container Apps ジョブ オペレーター | ポータルのリソースグループ | 基盤管理者が画面から、定期通知のジョブを起動する。ジョブを作る・変える・消す操作はない |
| ポータルの ID（`id-alz-portal`） | Foundry User | エージェントの置き場所 | エージェントの版を、リポジトリの定義に合わせて作り、呼び出す。エージェントが Azure を読むのは、プロジェクトの ID で、この ID ではない（[ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.md)） |
| ポータルの ID（`id-alz-portal`） | `alz-portal-mail`（種まきが作るロール） | ポータルのリソースグループ | 操作は 2 個（送信の窓口の読み取りと書き込み）。Azure は、メールの送信の権限を、窓口の書き込みで判定する（閲覧者では断られ、この 2 つで送れることを実環境で確かめた）。窓口の設定は書き換えられるが、鍵を読む操作も、消す操作もない（書き換えは、毎日の差分の確認で見つかり、パイプラインが戻す）。ジョブと窓口は、このロールより後にできるので、範囲はリソースグループにする（中にあるのは 1 つずつ） |

Microsoft Graph の権限（アプリケーションの権限）は、種まきが ID ごとに与え、ほかは外す。

| ID | Graph の権限 | 使い道 |
|:--|:--|:--|
| plan | `Application.Read.All`、`Group.ReadBasic.All`、`User.ReadBasic.All` | チームとアプリの登録の plan（読むだけ） |
| directory | `Application.Read.All`、`Application.ReadWrite.OwnedBy`、`Group.Create`、`Group.ReadBasic.All`、`User.ReadBasic.All` | チームのグループとアプリの登録を作る。変えられるのは、自分が所有者のものだけ。グループの名前と説明は、テナント全体で読む（手で消されたグループを見分ける。[DES-008](DES-008-teams.md)） |
| vending | `Application.Read.All`、`Group.ReadBasic.All` | 払い出しの使う人に書いたチームの、グループの ID と、チームのアプリの、サービスプリンシパルの ID を読む |
| ポータルの ID | `Application.Read.All`、`Group.Create`、`Group.ReadBasic.All`、`User.Create`、`User.ReadBasic.All` | チームのメンバーの足し引き（所有者のグループだけ）、アカウントの作成 |

ほかの CI 用の ID は、Graph の権限を持たない。Graph の権限や、テナントの設定に書く権限が要る ID は、種まきが作り、同じ実行で権限を与える。
ほかの ID は、bootstrap スタックが作る。

governance がロールを割り当て・削除できるのは、次をすべて満たす場合だけ。

1. 割り当て先がサービスプリンシパル（ポリシーのマネージド ID）である。人やグループには割り当てられない。
2. ロールが `config/policy-roles.yaml` にある。ALZ のポリシーが修復に使うロールの一覧。
3. 割り当て先が、CI 用の ID でも、ポータルの ID でもない。自分やほかの ID の権限を広げられない。

この条件が実際に効くことは、実環境で governance の ID を使って確かめた
（[ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.md) の表）。
割り当て先の種類（`principalType`）を書かない割り当ても拒否されるので、ポリシーのスタックは必ず書く。

設計上の判断。

- plan は読み取り専用なので、state のロックを取れない。PR の plan はロックを取らずに実行する。
- state がまだないスタックでは、`terraform init` が空の state を書き込もうとして、読み取り専用の ID では失敗する。
  plan のジョブは state の有無を先に確かめ、なければ手元の空の state から plan を作る。
  state を最初に作るのは、apply のジョブ（スタック用の ID）。
- 管理グループの範囲で、所有者に相当するロールを持つ CI 用の ID は、bootstrap だけにする。サブスクリプションの範囲で
  所有者になるのは、management（管理用とセキュリティ用）、connectivity（接続用）、vending（払い出したもの）だけにする。
  `bootstrap` スタックは、決めた 3 つの基盤用サブスクリプションの外では、ほかの ID に所有者を与えない。
  ユーザー アクセス管理者は、どこでも与えない。plan の検査と実環境テストが確かめる。
- 管理グループを作る ID と、サブスクリプションを動かす ID は bootstrap にする。governance には作らせない。
  管理グループを作った ID は、その管理グループの所有者になる。サブスクリプションを動かすには、
  条件のないロール割り当ての権限が要る。どちらも、governance の条件を無意味にする
  （[ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.md)）。
- テナントルートにロールを割り当てる権限は、どの ID にも与えない。権限の範囲は、
  種まきが作った最上位の管理グループ（`alz`、`alz-canary`）と、常設部分のサブスクリプションに限る。
  基盤用サブスクリプションは `alz` の下に置き、権限は階層から継承する。
- スタックごとに、扱ってよいリソースの種類を `config/stacks.yaml` に書く。
  強い権限の ID で apply するスタックに、関係のないリソースを紛れ込ませないため。
- management は、基盤のリソース（ログの保存先など）を作る。予算だけを置くサブスクリプションには、
  予算を扱うロールだけを与える（[DES-004](DES-004-management.md)）。
- management と connectivity は、はじめは共同作成者だった。共同作成者は自分の権限を広げられないので、そのほうが安全だが、
  Defender for Cloud の「機密データの検出」が有効にならなかった（[ADR-0016](../adr/ADR-0016-defender-for-cloud.md)）。
  所有者にしても、管理グループに割り当てたポリシーは変えられず、適用除外も作れない
  （サブスクリプションの所有者だけの ID では、Azure が断る。[ADR-0033](../adr/ADR-0033-users-own-their-subscription.md)）。
- ネットワークの管理（AVNM）の範囲に管理グループを指定するには、その管理グループで
  「仮想ネットワークへの書き込み」（`Microsoft.Network/virtualNetworks/write`）を許可されている必要がある
  （ないと、作成が `LinkedAuthorizationFailed` で失敗する。実環境で確かめた）。
  組み込みロールでこれを満たすのは、ネットワーク共同作成者など範囲の広いものだけなので、
  この操作だけのロールを `bootstrap` スタックが作り、connectivity に `alz` で与える。
  作るロールは、操作を 1 つずつ列挙する。ワイルドカードと権限の管理（`Microsoft.Authorization`）を
  含むロールは、plan の検査が止める。
- 払い出し用の ID（vending）は、基盤のほかの ID と分ける。払い出したサブスクリプションでは所有者になるが、
  基盤用と常設部分のサブスクリプションでは、上の表にあるもの（ネットワークに結び付ける、ログの送り先に指定する、
  エージェントのプロジェクトを作る、読むなど）のほかに権限を持たない
  （[ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.md)、[ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.md)）。
- スタックが使うリソースプロバイダーは、スタックが自分で登録する。登録してよいものは
  `config/stacks.yaml` の `resource_providers` に書く
  （[ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.md)）。

### 残る危険

- bootstrap は、`alz` の下で所有者に相当する。ID を作ってロールを割り当てることもできる。
  bootstrap で apply するスタック（`stacks/bootstrap`、`stacks/management-groups-canary`、
  `stacks/management-groups`）と `modules/management-groups` の変更は、
  ほかの変更より慎重にレビューする。
- connectivity は、`alz` の下のすべてのサブスクリプションで、仮想ネットワークを作成・変更できる
  （削除はできない）。AVNM の範囲に管理グループを指定するための Azure の要件で、AVNM を使う限りなくせない。
- management と connectivity は、受け持つ基盤用サブスクリプションの中で、だれにでも、どのロールでも割り当てられる。
  使えるのは、`main` の内容で動く apply のジョブだけ（[ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.md)）。
  割り当てを変える `.tf`（`stacks/connectivity/dns.tf` など）は、慎重にレビューする。接続のスタックが vending に渡すロールと、
  その条件は、plan の検査が確かめる。
- vending は、払い出したすべてのサブスクリプションの所有者で、利用者のリソースも変更できる。
  管理グループ共同作成者として、`alz` の下の管理グループを作成・変更・削除することもできる
  （サブスクリプションを動かせるのは、自分が所有者のものだけ）。`stacks/landing-zones` の変更は、慎重にレビューする。
- `config/policy-roles.yaml` にはユーザー アクセス管理者がある（ALZ のセキュリティ基準の監視と、
  監視エージェントの配布のポリシーが使う）。所有者は、入れていない（使う割り当てを、この基盤は外している）。
  governance は、ポリシーの定義と割り当てを書き換えられるので、
  ポリシーのマネージド ID を通じて、`alz` の下でできることが広い。ALZ の方式に伴う性質で、なくせない。
- directory とポータルの ID の `Group.Create` と、ポータルの ID の `User.Create` は、テナントの範囲の権限。
  グループとアカウントを、いくつでも作れる。directory は `main` の apply のジョブでしか使えず、作るものは定義で決まる。
  ポータルの ID は、承認された申請の後にだけ、アカウントを作る（[DES-008](DES-008-teams.md)）。
- 読み取りだけの `plan` は、リポジトリに書き込める人が、ブランチのワークフローからも使える。読めるのは、Azure の構成と state
  （シークレットは置いていない）。変更用の ID は、`main` の内容でしか使えない。`main` に入れる前に人の目を通すには、
  `main` の保護と、環境の承認者を設定する（[OPS-001](../operations/OPS-001-initial-setup.md)）。

## 5. テナント全体の管理グループの設定

種まきが設定する。基盤を削除しても残す。

| 設定 | 値 | 理由 |
|:--|:--|:--|
| 新しいサブスクリプションの既定の配置先 | `alz` | 管理グループを指定せずに作られたサブスクリプションが、階層の外に置かれない |
| 管理グループの作成に権限を求める | 有効 | 既定では、テナントのだれでも管理グループを作れる |

## 6. パイプライン

スタックの一覧は `config/stacks.yaml` にある。上から順にデプロイし、下から順に削除する。

| ワークフロー | 内容 |
|:--|:--|
| `terraform.yaml` | 1 つのスタックの plan、apply、実環境テスト。ほかのワークフローから呼び出す |
| `landing-zone.yaml` | 基盤のパイプライン。常設部分、検証用の階層、本番の基盤、すべての払い出しの順。PR で plan。`main` へのマージで、常設部分に apply し、基盤がデプロイ済みなら基盤にも apply する。手動で全体のデプロイと削除（[DES-003](DES-003-governance.md) の 4 章）。常設部分は削除しない |
| `vending.yaml` | 払い出しのパイプライン。利用者の申請（払い出しの定義とチームの定義の変更）を、その 1 件だけ適用する（[DES-006](DES-006-vending.md) の 3 章） |
| `portal.yaml` | ポータルのパイプライン。PR で画面のテストと plan。`main` へのマージで、配布物を作ってデプロイし、デプロイしたポータルを確かめる（[DES-007](DES-007-portal.md)） |
| `ci.yaml` | 静的検査と単体テスト。どの PR でも動く。ポータルの PR が変えてよい範囲も、ここで確かめる |
| `updates.yaml` | 週次の確認（版、エージェントのモデル、英語版の文書）。差があれば Issue |
| `agents.yaml` | エージェントの評価。週次と、エージェントを変えたマージ（配る前）に動く |
| `retry.yaml` | 上のパイプライン（`landing-zone.yaml`、`vending.yaml`、`portal.yaml`）が `main` で失敗したら、失敗したジョブだけを動かし直す（2 回まで） |
| `setup.yaml` | 紹介ページから始める初期設定（種まきと、最初の設定）と、全部の片付け。実行する人が、画面に出る番号で Azure にサインインして動く |
| `samples.yaml` | 見本のアプリを、利用者（チーム）の立場でデプロイして確かめる。手で起動する |

1 つのスタックの流れ。

```mermaid
flowchart LR
  P[plan<br>ID: plan<br>ロックなし] --> C1[plan の検査]
  C1 -->|差分あり かつ main| A[plan を作り直す<br>ID: スタック用]
  A --> C2[plan の検査]
  C2 --> AP[apply]
  AP --> S[実環境テスト<br>ID: plan]
```

- plan のジョブは、apply 用の ID のクライアント ID を Azure から読んで、apply のジョブへ渡す。
  クライアント ID は秘密ではない。設定ファイルに書くのは plan 用の ID のものだけ（`config/seed.yaml`）。
- apply のジョブは plan を作り直す。plan のジョブの後に実環境が変わっていても、
  検査を通ったものだけが適用される。plan のファイルは成果物として保存しない（公開リポジトリのため）。
- サブスクリプションを新しく作る払い出しでは、apply のジョブが、plan を作り直す前に、作るところだけを先に適用して、
  作った ID の権限が効くのを待つ（[DES-006](DES-006-vending.md) の 4 章）。この適用だけは、plan の検査を通らない
  （対象は、エイリアスを作る操作と、作った時刻の控えの 2 つだけ。消すことも、変えることもない）。
  Databricks の一式を初めて作るときも、ワークスペースと、通信の決まりの割り当てだけを、先に適用する
  （[DES-006](DES-006-vending.md) の 7.5）。これも、plan の検査を通らない。
- apply が失敗したら、デプロイでも削除でも、apply のジョブが、続きから（plan、検査、apply を）自動でやり直す
  （`uv run alzkit ci reapply`）。人が「失敗したジョブをやり直す」を押すのと同じことを、ジョブの中でする。
  - どの失敗でも、2 分と 5 分おいて、2 回までやり直す（始めてから 1 時間半まで）。Azure には「ほかの変更の途中」「反映待ち」の
    断り方が多く、リソースの `retry` に全部は書いておけないため。設定の間違い、枠の不足、ポリシーの拒否は、やり直しても通らないので、
    2 回で止めて、理由を出す。
  - 次の 2 つは、待てば必ず通るので、1 分おきに、最初の失敗から 1 時間までやり直す。
    - Azure が書き込みを受け付けた直後の読み取りが「ない」（404）か「見えない」（403）と返ったとき。ものはできているが、
      `azapi` は、作成の完了を確かめる途中の読み取りでは待たずに失敗にする。このとき、できたものが state に入らないことがあり、
      そのままデプロイし直すと「もうある」と断られ続ける。やり直す前に、state に入れる。
      新しいテナントへのデプロイで、ポリシーの定義 1,000 件あまりのうち 1 件で起きた（2026-12-27）。どの種類のリソースでも起こりうる。
    - 作ったばかりの Databricks に断られたとき（[DES-006](DES-006-vending.md) の 7 章）。
  - 予約の購入だけは、自動ではやり直さない。人が、買えているかを確かめてからやり直す。
- apply のほかの失敗（部品のダウンロード、ランナー、実環境テストなど）は、`retry.yaml` が、2 分おいて、失敗したジョブと、その後の
  ジョブだけを動かし直す（2 回まで）。後の実行があるときは、動かし直さない（起動したときの古い内容で、巻き戻さないため。
  払い出しは、いつも最新の内容で適用するので、動かし直す）。サブスクリプションの作成を断られたときも、動かし直さない
  （[DES-006](DES-006-vending.md) の 4 章）。リポジトリの内容は読まず、使う権限は `actions: write` だけ。
- apply するのは `main` だけ。ほかのブランチから手動で実行すると plan になる。
- フォークと Dependabot の PR では、Azure に接続するジョブを実行しない。
- 接続のスタックでは、apply の前に、費用のかかる部品を使っている側が手放す（`uv run alzkit detach`。
  [ADR-0047](../adr/ADR-0047-detach-before-removal.md)）。ポリシーの効果を止め（governance）、払い出しが手放し
  （vending）、スポークにハブのゲートウェイを使わせない接続を反映し、ハブの VNet を DDoS 保護プランから外す（connectivity）。plan のジョブが手放すものを表示し、
  何もなければ（ふだん）、手放すジョブは動かない。変更用の ID は `terraform.yaml` だけを信頼するので、ここに置く。
  管理のスタックの前にも、切り替え項目で外す割り当て（AMBA など）を強制しないようにする（governance）。
- 管理のスタックでは、AMBA を無効にしたあと、AMBA のポリシーが作ったアラートのルールが残っていれば、
  plan のジョブが表示し、差分がなくても apply のジョブが消す（`uv run alzkit amba cleanup`。
  [ADR-0044](../adr/ADR-0044-amba.md)）。
- Azure に接続するジョブでは、ほかの実行が作ったキャッシュを使わない。

### plan の検査（`tests/plan`）

| 検査 | 対象のスタック |
|:--|:--|
| 作り直すと影響が大きい種類のリソースを、許可なく削除・作り直ししない。払い出しのスタックの許可は、払い出しの名前つきで書く。切り替え項目を無効にして消える部品（`TOGGLED_RESOURCES`）の削除は、許可がなくても通す（作り直しは止める） | すべて |
| 宣言した種類（`config/stacks.yaml` の `resource_types`）のリソースだけを扱う | すべて |
| 宣言したもの（同 `resource_providers`）のほかに、リソースプロバイダーを登録しない。登録のほかの操作を呼ばない | すべて |
| CI 用の ID を所有者にするのは、決めた 3 つの基盤用サブスクリプションだけ。ユーザー アクセス管理者は与えない | `bootstrap`、`connectivity` |
| ロールを割り当てる権限は、必ず条件つきで与える | `bootstrap`、`connectivity` |
| 作るロールは、操作を 1 つずつ列挙する（ワイルドカードと権限の管理を含まない。権限の管理で入れてよいのは、ポリシーの割り当ての読み取りと、適用除外の対象への指定だけ） | `bootstrap` |
| 作るロールの操作と、ID ごとのロール割り当てが、実環境テストと同じ設計（`tests/spec/role_designs.py`）どおり | `bootstrap` |
| ハブのサブネットの適用除外が、接続用サブスクリプションの全体に 1 つだけで、外すのは経路表のポリシー 1 つだけ | `policy-canary`、`policy` |
| 接続のスタックが vending に渡すロールが、カスタムの Private DNS ゾーンの 2 つだけで、ロールを割り当てるほうには条件がある | `connectivity` |
| カスタムの Private DNS ゾーンで使う人に渡すロールが、レコードの登録と閲覧者だけ | `landing-zones` |
| リージョンを外して、AVNM の接続の構成を消すのは、基盤の削除のときだけ | `connectivity` |
| 買った予約を、変えない、消さない。新しく買う分の合計が、上限に収まる | `purchases` |
| AMBA のアラートの説明が、通知の条件に合う | `policy-canary`、`policy` |
| ポリシーのマネージド ID に割り当てるロールが、`config/policy-roles.yaml` にある | `policy-canary`、`policy` |
| ポリシーのマネージド ID が、割り当ての値で指す基盤のリソースの、どれにもロールを持つ | `policy` |
| ロール割り当てに、割り当て先の種類を書いている | `policy-canary`、`policy` |
| ポリシーの割り当てに、ライブラリの仮の値が残っていない | すべて |

実環境テスト（`tests/spec/test_bootstrap.py`）が確かめることと、要件との対応は、
[要件定義書の 9 章](../requirements/REQ-001-requirements.md)（自動生成）にある。

ロールの設計（作るロールの操作と、ID ごとのロール割り当て）は、`tests/spec/role_designs.py` の 1 か所に書き、
実環境テストと、`bootstrap` の plan の検査（`tests/plan/test_bootstrap_roles.py`）の両方が使う。実環境テストは
apply の後にしか動かないので、`stacks/bootstrap/roles.tf` だけを直して設計を直し忘れると、マージの後で落ち、
後ろの段がすべて止まる（2026-12-21 に起きた）。plan の検査が同じ設計で確かめるので、PR の段階で落ちる。

## 7. スタックを足すとき

1. `config/stacks.yaml` に足す（名前、apply 用の ID、区分、扱ってよいリソースの種類、登録するリソースプロバイダー）。
   位置は、依存の順で決める。ポリシーが参照するリソースを作るスタックは、ポリシーより上に置く
   （[ADR-0024](../adr/ADR-0024-policy-after-platform-resources.md)）。
2. 新しい ID を使うなら、`stacks/bootstrap/roles.tf` にその ID の権限を書き、
   `tests/spec/role_designs.py` に、その ID が持つはずのロールを書く（plan の検査と実環境テストが使う）。
3. `stacks/<名前>/` を作る。backend は `azurerm` を空で宣言する（置き場所はパイプラインが渡す）。
   リソースプロバイダーは、`config/stacks.yaml` に書いたものを `azapi_resource_action` で登録する。
4. `tests/spec/test_<名前>.py` に、デプロイ後の仕様を書く（名前の `-` は `_` にする）。
5. 基盤のスタックなら、`landing-zone.yaml` に、一覧と同じ位置でデプロイのジョブと削除のジョブ（逆順）を足す。
   順序と ID が一覧と合っていることは、単体テストが確かめる。
   ポータルのスタック（区分 `portal`）は、`portal.yaml` が扱う。基盤のパイプラインには足さない。
6. 削除後に残ってはいけないものを、`tests/spec/test_destroyed.py` に足す。
7. ポリシーの修復用の ID が、このスタックのリソースを対象にしたロールを要るなら、
   `modules/policy/settings.tf` の `resource_groups_ready` に、リソースグループを足す。
