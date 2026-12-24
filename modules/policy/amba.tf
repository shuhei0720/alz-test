# AMBA のログ検索のアラートが使う ID（management スタックが作る）に、最上位の管理グループで
# 「監視閲覧者」を割り当てる。アラートのルールは、この ID で、各サブスクリプションのリソースのログを読む。
# 本番の階層で、切り替え項目 amba が有効なときだけ。
#
# ID は、このスタックより先に management スタックが作る。まだないとき（初めて有効にした PR の plan）は
# 割り当てず、main の apply で、management の後に割り当てる。

locals {
  amba_monitoring = var.hierarchy == "root" && local.toggles.amba
  # 監視閲覧者。governance の ID が割り当てられるロール（config/policy-roles.yaml）。
  monitoring_reader_role_id = "43d0d8ad-25c7-4714-9337-8ba259a9fe05"
}

data "azapi_resource" "amba_identity" {
  count = local.amba_monitoring ? 1 : 0

  type             = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  resource_id      = local.resources.amba_identity_id
  ignore_not_found = true

  response_export_values = ["properties.principalId"]
}

resource "azapi_resource" "amba_monitoring_reader" {
  count = local.amba_monitoring && try(data.azapi_resource.amba_identity[0].exists, false) ? 1 : 0

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = "${local.group_id_prefix}${local.hierarchy.top_id}"
  name      = uuidv5(local.role_assignment_namespace, "amba/${local.monitoring_reader_role_id}")

  body = {
    properties = {
      roleDefinitionId = "/providers/Microsoft.Authorization/roleDefinitions/${local.monitoring_reader_role_id}"
      principalId      = data.azapi_resource.amba_identity[0].output.properties.principalId
      principalType    = "ServicePrincipal"
    }
  }

  replace_triggers_refs = ["properties.principalId", "properties.roleDefinitionId"]

  response_export_values = []
  retry                  = local.retry
}
