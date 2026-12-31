# 払い出し 1 件。利用者に渡すサブスクリプションと、その初期構成。
#
# - 定義は config/landing-zones/<名前>.yaml。このスタックを、払い出しごとに 1 回ずつ実行する（state も 1 つずつ）
# - サブスクリプションは、新しく作るか、既存のものを使う
# - 管理グループへの配置、リソースプロバイダーの登録、使う人へのロール割り当て、予算
# - どのサブスクリプションにも置く共通の設定（Defender for Cloud、アクティビティログの送信、サービス正常性の通知）
# - VNet（network.tf）。アドレスは、基盤が空いている範囲から割り当てる
# - ポリシーの適用除外（exemptions.tf）。期限つき
#
# 定義で取り消し（removed: true）を指定するか、定義のファイルを消して apply すると、ここで作ったものを消す。
# サブスクリプションそのものは消さない（既定の配置先である最上位の管理グループへ戻る）。
#
# このスタックは vending の ID で apply する。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

locals {
  stack_name = "landing-zones"
  stack      = one([for stack in module.config.stacks : stack if stack.name == local.stack_name])

  root_id   = module.config.root_id
  tags      = module.config.tags
  toggles   = module.config.toggles
  resources = module.config.platform_resources

  # 定義。ファイルがないか、取り消した払い出しなら null で、何も作らない。
  definition = try(module.config.landing_zones[var.name], null)
  defined    = local.definition != null

  # 新しく作るのは、定義に subscription_id がないときだけ。
  create          = local.defined && try(local.definition.subscription_id, null) == null
  subscription_id = local.create ? azapi_resource_action.subscription[0].output.properties.subscriptionId : try(local.definition.subscription_id, null)
  subscription    = local.defined ? "/subscriptions/${local.subscription_id}" : null

  # 廃止した払い出しは、廃止用の管理グループへ移す。ほかは変えない。
  group = try(local.definition.decommissioned, false) ? "decommissioned" : try(local.definition.management_group, null)

  role_ids = {
    owner       = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
    contributor = "b24988ac-6180-42a0-ab88-20f7382dd24c"
    reader      = "acdd72a7-3385-48ef-bd42-f606fba81ae7"
    # 予約の購入者。購入用の ID に付ける（purchases.tf）。
    reservation_purchaser = "f7b75c60-3036-4b75-91c3-6b41c27c1689"
  }
  # 使う人。チームは、チームのグループに、アプリ（<チーム>/<アプリ>）は、そのサービスプリンシパルに割り当てる。
  # キーは、割り当てる相手とロールから決める。
  access_items = try(local.definition.access, [])
  # サービスを使うチームとアプリ（services.tf、data-service.tf、databricks.tf）も、同じように読む。
  access_teams = toset(concat(
    [for item in local.access_items : item.team if can(item.team)],
    keys(local.ai_users),
    local.data_users,
    local.databricks_users,
  ))
  access_applications = toset(concat(
    [for item in local.access_items : item.application if !can(item.team) && can(item.application)],
    local.ai_applications,
  ))
  team_groups = {
    for team, found in data.msgraph_resource.team : team => one(found.output.ids)
    if length(found.output.ids) > 0
  }
  # アプリの登録のアプリケーション ID と、サービスプリンシパルのオブジェクト ID。キーは <チーム>/<アプリ>。
  application_ids = {
    for key, found in data.msgraph_resource.application : key => one(found.output.app_ids)
    if length(found.output.app_ids) > 0
  }
  application_principals = {
    for key, found in data.msgraph_resource.application_principal : key => one(found.output.ids)
    if length(found.output.ids) > 0
  }
  access = merge(
    { for item in local.access_items : "${item.principal_id}/${item.role}" => item if !can(item.team) && !can(item.application) },
    {
      # まだ作っていないチーム（同じ申請で足したチーム）は、PR の plan では飛ばす。
      # マージのあとは、チームのスタックが先に apply されるので、グループがある。
      for item in local.access_items : "team:${item.team}/${item.role}" => {
        principal_id   = local.team_groups[item.team]
        principal_type = "Group"
        role           = item.role
      } if can(item.team) && contains(keys(local.team_groups), try(item.team, ""))
    },
    {
      # アプリも同じ。まだ作っていないアプリ（同じ申請で足したアプリ）は、PR の plan では飛ばす。
      for item in local.access_items : "app:${item.application}/${item.role}" => {
        principal_id   = local.application_principals[item.application]
        principal_type = "ServicePrincipal"
        role           = item.role
      } if !can(item.team) && contains(keys(local.application_principals), try(item.application, ""))
    },
  )

  # ロール割り当ての名前（GUID）を決めるための名前空間。変えると、割り当てが作り直しになる。
  assignment_namespace = "5b0d1f2e-8a3c-4c61-9f47-2d6e7a9c4b10"

  # 作ったばかりのサブスクリプションやリソースグループ、登録したばかりのリソースプロバイダーは、
  # 反映されるまで少し時間がかかる。その間のエラーは、待ってやり直す。
  # 新しく作ったサブスクリプションでは、作成者（払い出し用の ID）の所有者の権限が効くまでの 403 も、待ってやり直す。
  # 既存のものでは、やり直さない（承認の前の準備が抜けているときに、すぐ失敗させる）。
  retry_not_ready = concat(
    module.config.retry.not_ready,
    ["SubscriptionNotFound"],
    local.create ? ["AuthorizationFailed"] : [],
  )
  # 作ったばかりのサブスクリプションを管理グループに置こうとすると、階層との同期が終わるまで、こう断られる:
  # 409「Subscription … is still being synchronized with Management Groups, so permissions cannot be
  # verified yet. Please retry later.」（2026-12-25、実環境で確認）。待ってやり直す。
  retry_hierarchy_sync = ["still being synchronized with Management Groups"]

  # 新しく作ったサブスクリプションには、作ってから最大 48 時間、予算を作れない（Cost Management が使えるようになるまで。
  # https://learn.microsoft.com/azure/cost-management-billing/costs/tutorial-acm-create-budgets ）。
  # その間は予算を作らず、48 時間たった後の最初の適用（毎日の定期実行か、この払い出しの次の申請）で作る。
  budget_wait  = "48h"
  budget_ready = local.create ? timecmp(plantimestamp(), timeadd(terraform_data.created[0].input, local.budget_wait)) >= 0 : true
  # VNet、サブネット、NSG、経路表を、ほかの操作が変えている途中に返るコード。待ってやり直す。
  # ネットワークグループから外すと、AVNM が、ピアリングと、基盤の経路表に書いた経路を、後から外す
  # （すぐには終わらない）。削除では、その途中に、サブネットや経路表を消すことになる。
  retry_network_busy = ["AnotherOperationInProgress", "RetryableError"]
}

# --- サブスクリプション ---------------------------------------------------------

# 請求先。請求の ID は公開しないので、設定のファイルではなく、state のリソースグループのタグにある（種まきが控える）。
data "azapi_resource" "billing" {
  count = local.create ? 1 : 0

  type        = "Microsoft.Resources/resourceGroups@2025-04-01"
  resource_id = module.config.control_plane.resource_group_id

  response_export_values = { scope = "tags.billing_scope" }

  retry = { error_message_regex = module.config.retry.transport }

  lifecycle {
    postcondition {
      condition     = try(self.output.scope, null) != null
      error_message = "サブスクリプションの請求先が控えられていない。初期設定で請求先を選ぶか、uv run alzkit seed apply --billing-scope <ID> を実行する。"
    }
  }
}

# 新しく作る。名前は <root_id>-<払い出しの名前>。
# 作る操作だけを行い、削除はしない。基盤を作り直しても、同じ名前で同じサブスクリプションを使い続ける。
resource "azapi_resource_action" "subscription" {
  count = local.create ? 1 : 0

  type        = "Microsoft.Subscription/aliases@2021-10-01"
  resource_id = "/providers/Microsoft.Subscription/aliases/${local.root_id}-${var.name}"
  method      = "PUT"

  body = {
    properties = {
      displayName = "${local.root_id}-${var.name}"
      workload    = try(local.definition.workload, "Production")
    }
  }
  # 実行の記録は公開されるので、請求先は出さない。
  sensitive_body = {
    properties = { billingScope = sensitive(data.azapi_resource.billing[0].output.scope) }
  }

  response_export_values = ["properties.subscriptionId"]

  # 同じ名前で頼み直しても、同じサブスクリプションが返るので、通信の切断はやり直してよい。
  retry = { error_message_regex = module.config.retry.transport }

  # ふだんは 20 秒ほどでできる。azapi は「頼みすぎ」（429）を、時間が切れるまで 1 分おきにやり直し、頼むたびに
  # Azure が待たせる時間が延びる（2026-12-31、実環境で確認。既定の 30 分では、30 回あまり頼んでいた）。早く止める。
  timeouts {
    create = "5m"
  }

  # 作るのは 1 回だけ。作った後に種類（workload）を書き換えても、作る操作はやり直さない
  # （できたサブスクリプションの種類は、この操作では変わらない）。待ち方（retry、timeouts）を変えたときも同じ。
  lifecycle {
    ignore_changes = [body, retry, timeouts]
  }
}

# 新しく作った時刻。予算を作れるようになる時刻を、ここから数える（locals の budget_ready）。
# plan の時に決まり、後から変えない。取り消して定義し直すか、基盤を作り直すと、そこから数え直す
# （予算が付くのが、その分だけ遅れる）。
resource "terraform_data" "created" {
  count = local.create ? 1 : 0

  input = plantimestamp()

  lifecycle {
    ignore_changes = [input]
  }

  depends_on = [azapi_resource_action.subscription]
}

# 決まった管理グループに置く。削除すると、既定の配置先（最上位の管理グループ）へ戻る。
# 置き場所を変えるときは、いったん最上位の管理グループへ戻してから、新しい管理グループに置く
# （先に新しいほうへ置くと、元の配置の削除が「その管理グループの下にない」で失敗する。実環境で確認）。
# 戻っている数秒の間も、最上位の管理グループのポリシーは効いている。
resource "azapi_resource" "placement" {
  count = local.defined ? 1 : 0

  type      = "Microsoft.Management/managementGroups/subscriptions@2023-04-01"
  parent_id = module.config.hierarchies["root"].groups[local.group].resource_id
  name      = local.subscription_id

  body = {}

  retry = { error_message_regex = distinct(concat(module.config.retry.transport, local.retry_not_ready, local.retry_hierarchy_sync, ["AuthorizationFailed"])) }
}

# 払い出しの名前のタグ（landing_zone）。予約の購入のスタックとポータルが、新しく作ったサブスクリプションを、
# このタグで見分ける（表示名は、所有者が変えられる）。今あるタグに重ねて書くので、利用者のタグは残る。
# 利用者が消しても、次の実行で戻す。取り消しても、タグは残す（何もしない）。
resource "azapi_update_resource" "subscription_tag" {
  count = local.defined ? 1 : 0

  type        = "Microsoft.Resources/tags@2024-03-01"
  resource_id = "${local.subscription}/providers/Microsoft.Resources/tags/default"

  body = {
    properties = { tags = { landing_zone = var.name } }
  }

  retry = { error_message_regex = distinct(concat(module.config.retry.transport, local.retry_not_ready, ["AuthorizationFailed"])) }
}

# --- リソースプロバイダー -------------------------------------------------------
#
# 基盤のポリシーと、ここで作るリソースに要るものを登録する。
# 登録するのは config/stacks.yaml の resource_providers にあるものだけ（plan の検査が確かめる）。
# 登録は取り消さない。

resource "azapi_resource_action" "provider" {
  for_each = local.defined ? toset(local.stack.resource_providers) : []

  type        = "Microsoft.Resources/subscriptions@2021-04-01"
  resource_id = local.subscription
  action      = "providers/${each.key}/register"
  method      = "POST"

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  # 機能は、登録した後のリソースプロバイダーの登録で行き渡る。
  depends_on = [azapi_resource_action.encryption_at_host]
}

# ホストでの暗号化の機能。基盤のガードレール（Enforce-GR-Compute0 の Deny-VmAndVmss-Encryption-Host）が、
# 仮想マシンにホストでの暗号化を求めるので、これがないと、払い出したサブスクリプションに仮想マシンを 1 台も作れない
# （2026-12-20、実環境のサンプルで確認）。承認の要らない機能で、登録はすぐ済む。登録は取り消さない。
resource "azapi_resource_action" "encryption_at_host" {
  count = local.defined ? 1 : 0

  type        = "Microsoft.Features/featureProviders/subscriptionFeatureRegistrations@2021-07-01"
  resource_id = "${local.subscription}/providers/Microsoft.Features/featureProviders/Microsoft.Compute/subscriptionFeatureRegistrations/EncryptionAtHost"
  method      = "PUT"

  body = { properties = {} }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }
}

# --- 使う人 ---------------------------------------------------------------------

# チームのグループのオブジェクト ID。チームのスタック（stacks/entra）が作ったグループを、
# 命名規則で決まる一意な名前で、Microsoft Graph から読む。まだないチームは、空の一覧になる。
data "msgraph_resource" "team" {
  for_each = local.access_teams

  url = "groups"
  query_parameters = {
    "$filter" = ["uniqueName eq '${module.config.entra_names.team_group_prefix}${each.key}'"]
    "$select" = ["id"]
  }
  response_export_values = { ids = "value[].id" }
}

# チームのアプリのサービスプリンシパルのオブジェクト ID。チームのスタックが作ったアプリの登録を、
# 命名規則で決まる一意な名前（<application_name_prefix><チーム>-<アプリ>）で読み、
# そのアプリケーション ID で、サービスプリンシパルを読む。まだないアプリは、空の一覧になる。
data "msgraph_resource" "application" {
  for_each = local.access_applications

  url = "applications"
  query_parameters = {
    "$filter" = ["uniqueName eq '${module.config.entra_names.application_name_prefix}${replace(each.key, "/", "-")}'"]
    "$select" = ["appId"]
  }
  response_export_values = { app_ids = "value[].appId" }
}

data "msgraph_resource" "application_principal" {
  for_each = local.application_ids

  url = "servicePrincipals"
  query_parameters = {
    "$filter" = ["appId eq '${each.value}'"]
    "$select" = ["id"]
  }
  response_export_values = { ids = "value[].id" }
}

resource "azapi_resource" "access" {
  for_each = local.access

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = local.subscription
  name      = uuidv5(local.assignment_namespace, "${var.name}/${each.key}")

  body = {
    properties = {
      # サブスクリプションのスコープでは、Azure はサブスクリプションつきの ID を返す。同じ形で書く。
      roleDefinitionId = "${local.subscription}/providers/Microsoft.Authorization/roleDefinitions/${local.role_ids[each.value.role]}"
      principalId      = each.value.principal_id
      principalType    = each.value.principal_type
    }
  }

  # 割り当て先は更新できない。
  replace_triggers_refs = ["properties.principalId"]

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, ["PrincipalNotFound"]) }
}

# --- 予算 -----------------------------------------------------------------------

# 予算は責任者に知らせるだけで、課金は止めない。
# 新しく作ったサブスクリプションでは、作れるようになってから作る（locals の budget_ready）。
resource "azapi_resource" "budget" {
  count = local.defined && local.budget_ready ? 1 : 0

  type      = "Microsoft.Consumption/budgets@2026-06-01"
  parent_id = local.subscription
  name      = "budget-${var.name}"

  body = {
    properties = {
      category  = "Cost"
      amount    = local.definition.budget
      timeGrain = "Monthly"
      timePeriod = {
        # 作るときは、その月の初日でなければならない（過去の月は Azure が拒否する）。
        # 作ったあとは変えない（下の ignore_changes）。
        startDate = formatdate("YYYY-MM-01'T'00:00:00Z", plantimestamp())
      }
      notifications = {
        for name, notification in module.config.budget_notifications : name => {
          enabled       = true
          operator      = "GreaterThan"
          threshold     = notification.threshold
          thresholdType = notification.type
          contactEmails = [local.definition.owner]
          locale        = "ja-jp"
        }
      }
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  lifecycle {
    ignore_changes = [body.properties.timePeriod]
  }
}

# --- サブスクリプションごとの共通の設定 -------------------------------------------

# Defender for Cloud のプランと通知先、アクティビティログの送信、サービス正常性の通知。
# - Defender のプランは、定義の defender_plans。書いていなければ、全体の既定（プロファイルの defender_plans）と同じ。
#   通知は、基盤のセキュリティ担当と、この払い出しの責任者に届く
# - サービス正常性の通知は、この払い出しの責任者に届く
# 取り消すと、プランは無料の段階に戻り、ほかの設定は消える。
module "subscription_settings" {
  count = local.defined ? 1 : 0

  source          = "../../modules/subscription-settings"
  config_dir      = "${path.root}/../../config"
  subscription_id = local.subscription
  defender_plans  = try(local.definition.defender_plans, null)
  owner           = local.definition.owner
  retry_errors    = distinct(concat(local.retry_not_ready, ["AuthorizationFailed"]))

  depends_on = [azapi_resource_action.provider]
}
