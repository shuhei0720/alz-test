# 予約の購入。払い出し 1 件の定義にある購入（purchases）を、1 回ずつ買う。
#
# - 定義は config/landing-zones/<名前>.yaml の purchases。購入のある払い出しごとに 1 回ずつ実行する（state も 1 つずつ）
# - 予約は、その払い出しのサブスクリプションにだけ効く（適用の範囲は 1 つのサブスクリプション）。請求先も同じ
# - 買う操作だけを行う。予約は取り消せない取引なので、削除の操作はない。state から消えても、買ったものは残る
# - 書いた項目は、変えることも消すこともできない。plan の検査が断る（tests/plan/test_purchases.py）
# - 新しく買う分の合計の上限（config/settings.yaml の purchases）も、plan の検査が確かめる。
#   PR の plan では小売価格からの概算で、apply の直前の plan では Azure の見積もりで比べる
# - 自動で更新しない（期間が終わったら、要るなら、また申請する）
#
# このスタックは purchasing の ID で apply する。この ID は、予約の購入者のロールを、払い出しのスタックが
# 購入のあるサブスクリプションに直接付ける（上の階層から受け継いだロールでは、Azure が買わせない。実環境で確認）。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

locals {
  root_id = module.config.root_id

  # 定義。ファイルがないか、取り消した払い出しなら、何も買わない。
  definition = try(module.config.landing_zones[var.name], null)
  purchases  = { for item in try(local.definition.purchases, []) : item.name => item }

  # サブスクリプション。既存のものは定義に、新しく作ったものは、払い出しのスタックが付けたタグ
  # （landing_zone = 払い出しの名前）で探す。表示名は、所有者が変えられるので使わない。
  # まだ作っていなければ（払い出しの申請の PR の plan）、何も買わない。
  given           = try(local.definition.subscription_id, null)
  subscription_id = local.given != null ? local.given : try(one(data.azapi_resource_list.subscriptions[0].output.ids), null)
  bought          = local.subscription_id == null ? {} : local.purchases
  subscription    = local.subscription_id == null ? null : "/subscriptions/${local.subscription_id}"

  billing_plans = { monthly = "P1M", upfront = "Upfront" }
}

data "azapi_resource_list" "subscriptions" {
  count = length(local.purchases) > 0 && local.given == null ? 1 : 0

  type      = "Microsoft.Resources/subscriptions@2022-12-01"
  parent_id = "/"

  response_export_values = {
    ids = "value[?tags.landing_zone == '${var.name}' && state == 'Enabled'].subscriptionId"
  }
}

# 予約の注文の別名を作ると、その内容で 1 回だけ買う。同じ名前でもう一度作っても、二重には買わない。
resource "azapi_resource_action" "reservation" {
  for_each = local.bought

  type        = "Microsoft.BillingBenefits/reservationOrderAliases@2022-11-01"
  resource_id = "/providers/Microsoft.BillingBenefits/reservationOrderAliases/${local.root_id}-${var.name}-${each.key}"
  method      = "PUT"

  # リージョンを書かない種類（Cosmos DB、Defender for Cloud の事前購入など）は、location を送らない。
  body = merge(
    { sku = { name = each.value.sku } },
    try(each.value.location, null) == null ? {} : { location = try(each.value.location, null) },
    {
      properties = merge(
        {
          displayName            = "${local.root_id}-${var.name}-${each.key}"
          billingScopeId         = local.subscription
          reservedResourceType   = each.value.resource_type
          term                   = each.value.term
          billingPlan            = local.billing_plans[each.value.billing]
          quantity               = each.value.quantity
          appliedScopeType       = "Single"
          appliedScopeProperties = { subscriptionId = local.subscription }
          renew                  = false
        },
        # 仮想マシンは、同じシリーズの別のサイズにも効くようにする（Azure の既定と同じ）。
        each.value.resource_type == "VirtualMachines" ? { reservedResourceProperties = { instanceFlexibility = "On" } } : {},
      )
    },
  )

  response_export_values = ["properties.provisioningState", "properties.reservationOrderId"]

  # 購入用の ID のロールは、払い出しのスタックが付けた直後のことがある。Azure に反映されるまでは断られる。
  retry = { error_message_regex = concat(module.config.retry.transport, ["AuthorizationFailed"]) }
}
