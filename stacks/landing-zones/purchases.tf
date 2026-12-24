# --- 予約の購入 -----------------------------------------------------------------
#
# 定義に購入（purchases）があるときだけ、購入用の ID に、予約の購入者のロールを、このサブスクリプションに
# 直接付ける。買うのは、購入のスタック（stacks/purchases）。
# Azure は、請求先のサブスクリプションに直接付いた、組み込みの所有者か予約の購入者のロールでしか買わせない
# （上の階層から受け継いだ所有者では、見積もりも断られた。実環境で確認）。
# 購入の項目は消せないので、一度付けたロールは、購入があるあいだ残る。

locals {
  purchasing = local.defined && length(try(local.definition.purchases, [])) > 0
  # 購入のスタックを apply する ID の名前（config/stacks.yaml）。
  purchasing_identity = one([for stack in module.config.stacks : stack.identity if stack.name == "purchases"])
}

# 購入用の ID のオブジェクト ID を読む。vending の ID は、この ID だけを読める（bootstrap スタックが付ける）。
data "azapi_resource" "purchasing_identity" {
  count = local.purchasing ? 1 : 0

  type        = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  resource_id = "${module.config.control_plane.cicd_identity_id_prefix}${local.purchasing_identity}"

  response_export_values = ["properties.principalId"]
}

resource "azapi_resource" "purchaser" {
  count = local.purchasing ? 1 : 0

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = local.subscription
  name      = uuidv5(local.assignment_namespace, "${var.name}/purchasing/reservation-purchaser")

  body = {
    properties = {
      roleDefinitionId = "${local.subscription}/providers/Microsoft.Authorization/roleDefinitions/${local.role_ids.reservation_purchaser}"
      principalId      = data.azapi_resource.purchasing_identity[0].output.properties.principalId
      principalType    = "ServicePrincipal"
    }
  }

  # 割り当て先は更新できない。
  replace_triggers_refs = ["properties.principalId"]

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, ["PrincipalNotFound"]) }
}
