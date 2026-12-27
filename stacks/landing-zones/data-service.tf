# データの一式。定義の services.data（docs/adr/ADR-0054-data-service.md）。
#
# - 中身は modules/data-service。ここでは、置く場所と、使うチームのグループを決めて渡す
# - 会社で共有する一式も、この払い出しに専用の一式も、同じ形で作る（AI の一式と同じ。services.tf）
# - 廃止した払い出しでも、そのまま残す（中のデータを消さない）。消すのは、取り消したときだけ

locals {
  data = try(local.definition.services.data, null)

  # 使うチーム。会社で共有するものは、チームの定義の data。専用のものは、定義の users。
  # Python の alzkit.services.data_users と同じ規則。
  data_users = local.data == null ? [] : try(local.data.shared, false) ? [
    for team, found in module.config.teams : team if try(found.data, false)
  ] : [for user in local.data.users : user.team]

  # 容量の大きさ（F2 なら 2）と、このサブスクリプションで使える上限（CU）。
  data_units = local.data == null ? 0 : tonumber(trimprefix(local.data.capacity, "F"))
  data_units_limit = one([
    for quota in try(data.azapi_resource_action.data_quota[0].output.quotas, []) : quota.limit if quota.name == "CapacityQuota"
  ])
}

# 上限は、サブスクリプションごとに Azure が決める。作ったばかりのサブスクリプションは 16（F16 まで）だった
# （2026-12-27、実環境で確認）。足りないときは、作る前に、直し方を添えて止める。
data "azapi_resource_action" "data_quota" {
  count = local.data == null ? 0 : 1

  type                   = "Microsoft.Fabric/locations@2023-11-01"
  resource_id            = "${local.subscription}/providers/Microsoft.Fabric/locations/${module.config.primary_region}"
  action                 = "usages"
  method                 = "GET"
  response_export_values = { quotas = "value[].{name: name.value, limit: limit}" }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  depends_on = [azapi_resource_action.provider]
}

resource "azapi_resource" "data_group" {
  count = local.data == null ? 0 : 1

  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription
  name      = "rg-${var.name}-data"
  location  = module.config.primary_region
  tags      = local.tags

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  lifecycle {
    precondition {
      condition     = local.data_units <= coalesce(local.data_units_limit, local.data_units)
      error_message = <<-EOT
        容量の大きさ ${local.data.capacity} は、このサブスクリプションの上限（F${coalesce(local.data_units_limit, 0)}）を超えています。
        データの一式の「容量の大きさ」を上限までにするか、Azure portal の「クォータ」で Microsoft Fabric の上限を上げてから、
        やり直してください。
      EOT
    }
  }

  depends_on = [azapi_resource_action.provider]
}

module "data" {
  source = "../../modules/data-service"
  count  = local.data == null ? 0 : 1

  name              = var.name
  subscription      = local.subscription
  resource_group_id = azapi_resource.data_group[0].id
  location          = module.config.primary_region
  tags              = local.tags
  administrator_id  = local.vending_principal_id

  capacity = local.data.capacity
  hours    = try(local.data.hours, null)
  teams = {
    # まだ作っていないチーム（同じ申請で足したチーム）は、PR の plan では飛ばす。
    for team in local.data_users : team => {
      display_name = module.config.teams[team].display_name
      group_id     = local.team_groups[team]
    } if contains(keys(local.team_groups), team)
  }

  fabric_readable = var.fabric_readable
  retry_errors    = concat(module.config.retry.transport, local.retry_not_ready)
}
