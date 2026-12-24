# Defender for Cloud の設定。
#
# - 脅威を検知するプラン（有料）。有効にするのは、設定に書いたものだけ
# - 通知先
# - Defender for Cloud が、払い出したサブスクリプションに自動で割り当てた MCSB を消す（基盤用は、種まきと policy のスタックが消す。modules/policy/benchmark.tf）
#
# どちらも、サブスクリプションに初めからある「設定」で、リソースのように作ったり消したりはできない。
# そこで、設定する操作と、削除のときに元へ戻す操作を、別々に書く。
# 設定に書いていないプランには触らない。

locals {
  selected_plans = var.defender_plans == null ? module.config.toggles.defender_plans : var.defender_plans

  # キーは Azure 側のプランの名前。段階を変えたとき（サーバーの P1 から P2 など）に、
  # 「消してから作る」ではなく、同じ設定の更新になる。
  plans = {
    for key in local.selected_plans :
    module.config.defender_plans[key].name => module.config.defender_plans[key]
  }

  # 通知は、基盤のセキュリティ担当に届く。払い出したサブスクリプションでは、責任者にも届く。
  emails = distinct(concat(module.config.contacts.security, var.owner == null ? [] : [var.owner]))

  contact_id = "${var.subscription_id}/providers/Microsoft.Security/securityContacts/default"

  # 同じサブスクリプションのプランを並べて変えると、Azure が 409（Another update operation is in progress）
  # で断ることがある。プランの多い production で、実環境で起きた。しばらく待てば通るので、再試行する。
  # production から free に戻したとき、SQL 系のプラン（SqlServers、OpenSourceRelationalDatabases）を Free に
  # する PUT が「Azure Security Center has no access to act on behalf of the subscription」（400）で断られた。
  # 段階は Free に変わっていて、数分後の同じ PUT は通った（2026-12-20）。これも再試行する。
  retry_plan_busy = concat(var.retry_errors, [
    "Another update operation is in progress",
    "has no access to act on behalf of the subscription",
  ])
}

# --- プラン ---------------------------------------------------------------------

# 有効にする。書いた内容を、そのまま送って置く（PUT）。
# azapi_update_resource は、いまの値を読んで書いた内容と混ぜてから送るので使わない。Azure は、無効の機能にも
# 追加の設定を付けて返し（Containers の ContainerSensor）、それを送り返すと断る。実環境で起きた。
# 書いた内容が変わったら、置き直す。外から変えられても、plan の差分には出ない（見つけるのは、毎日の実環境テスト）。
# 置き直すときは、main.tf の placement を上げる。
# API の版は 2024-01-01 に据え置く（src/alzkit/versions.py の HELD。2026-07-01 は、CSPM の機密データの検出に、
# まだないセキュリティオペレーターの ID を求めて断る）。
resource "azapi_resource_action" "plan" {
  for_each = { for name, plan in local.plans : "${name}/${local.placement}" => plan }

  type        = "Microsoft.Security/pricings@2024-01-01"
  resource_id = "${var.subscription_id}/providers/Microsoft.Security/pricings/${each.value.name}"
  method      = "PUT"

  body = {
    properties = merge(
      { pricingTier = "Standard" },
      each.value.sub_plan == null ? {} : { subPlan = each.value.sub_plan },
      length(each.value.extensions) == 0 ? {} : {
        extensions = [
          for name, enabled in each.value.extensions : { name = name, isEnabled = enabled ? "True" : "False" }
        ]
      },
    )
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_plan_busy) }
}

# 削除のとき（設定からプランを外したときも）は、無料の段階に戻す。
resource "azapi_resource_action" "plan_off" {
  for_each = local.plans

  type        = "Microsoft.Security/pricings@2024-01-01"
  resource_id = "${var.subscription_id}/providers/Microsoft.Security/pricings/${each.key}"
  method      = "PUT"
  when        = "destroy"

  body = {
    properties = { pricingTier = "Free" }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_plan_busy) }
}

# --- 通知先 ---------------------------------------------------------------------

# 重大度が高い警告を、基盤のセキュリティ担当と、サブスクリプションの所有者に知らせる。
# すでに設定があっても、この内容に置き換える（既存のサブスクリプションを使うときのため）。
# 外から変えられても、plan の差分には出ない。置き直すときは、main.tf の placement を上げる。
resource "azapi_resource_action" "contact" {
  for_each = toset([local.placement])

  type        = "Microsoft.Security/securityContacts@2023-12-01-preview"
  resource_id = local.contact_id
  method      = "PUT"

  body = {
    properties = {
      emails    = join(";", local.emails)
      isEnabled = true
      notificationsByRole = {
        state = "On"
        roles = ["Owner"]
      }
      notificationsSources = [
        { sourceType = "Alert", minimalSeverity = "High" },
        { sourceType = "AttackPath", minimalRiskLevel = "Critical" },
      ]
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, var.retry_errors) }
}

# 削除のときは、通知先の設定を消す。
resource "azapi_resource_action" "contact_off" {
  type        = "Microsoft.Security/securityContacts@2023-12-01-preview"
  resource_id = local.contact_id
  method      = "DELETE"
  when        = "destroy"
}

# --- 自動で割り当てられた MCSB --------------------------------------------------

# Defender for Cloud は、上の管理グループに MCSB の割り当てがないサブスクリプションに、MCSB を自動で割り当てる
# （SecurityCenterBuiltIn）。基盤の MCSB は、ALZ のライブラリが最上位の管理グループに割り当てる。階層に入る前から
# あったサブスクリプションには、自動の割り当てが残っていて、同じ推奨事項を二重に評価する。基盤全体の適用除外
# （modules/policy/benchmark.tf）も、残った割り当てには効かない。
# 管理グループに割り当てがあれば、Defender for Cloud は作り直さない（実環境で確かめた）ので、置いたときに 1 回だけ
# 消す。なければ、何もしない（Azure は 204 を返す）。プランを有効にすると作られることがあるので、その後に消す。
# 消すのは、払い出したサブスクリプション（責任者があるもの）だけ。払い出しの ID は所有者なので消せる。
# 基盤用のサブスクリプションでは、種まき（src/alzkit/seed.py）と、policy のスタック（modules/policy/benchmark.tf。
# 削除の後のデプロイし直しで作られた分）が消す。プランを置く CI 用の ID に、割り当てを消す権限は与えない。
resource "azapi_resource_action" "default_benchmark_off" {
  for_each = var.owner == null ? toset([]) : toset([local.placement])

  type        = "Microsoft.Authorization/policyAssignments@2026-07-01"
  resource_id = "${var.subscription_id}/providers/Microsoft.Authorization/policyAssignments/SecurityCenterBuiltIn"
  method      = "DELETE"

  retry = { error_message_regex = concat(module.config.retry.transport, var.retry_errors) }

  depends_on = [azapi_resource_action.plan]
}
