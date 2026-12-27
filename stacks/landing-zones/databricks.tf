# Databricks の一式。定義の services.databricks（docs/adr/ADR-0055-databricks-service.md）。
#
# - 中身は modules/databricks-service。ここでは、置く場所と、使うチームのグループを決めて渡す
# - 会社で共有する一式も、この払い出しに専用の一式も、同じ形で作る（AI の一式と同じ。services.tf）
# - 廃止した払い出しでも、そのまま残す（中のデータを消さない）。消すのは、取り消したときだけ

locals {
  databricks = try(local.definition.services.databricks, null)

  # 使うチーム。会社で共有するものは、チームの定義の databricks。専用のものは、定義の users。
  # Python の alzkit.services.team_users と同じ規則。
  databricks_users = local.databricks == null ? [] : try(local.databricks.shared, false) ? [
    for team, found in module.config.teams : team if try(found.databricks, false)
  ] : [for user in local.databricks.users : user.team]
}

resource "azapi_resource" "databricks_group" {
  count = local.databricks == null ? 0 : 1

  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription
  name      = "rg-${var.name}-databricks"
  location  = module.config.primary_region
  tags      = local.tags

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  depends_on = [azapi_resource_action.provider]
}

module "databricks" {
  source = "../../modules/databricks-service"
  count  = local.databricks == null ? 0 : 1

  name                    = var.name
  shared                  = try(local.databricks.shared, false)
  subscription            = local.subscription
  resource_group_id       = azapi_resource.databricks_group[0].id
  tenant_id               = module.config.tenant_id
  location                = module.config.primary_region
  tags                    = local.tags
  account_id              = var.databricks_account_id
  administrator_id        = local.vending_principal_id
  administrator_client_id = one(data.azapi_resource.vending_identity[*].output.properties.clientId)

  sql_size      = local.databricks.sql_size
  hosts         = try(local.databricks.hosts, [])
  client_ranges = try(local.databricks.client_ranges, [])
  teams = {
    # まだ作っていないチーム（同じ申請で足したチーム）は、PR の plan では飛ばす。
    for team in local.databricks_users : team => {
      display_name = module.config.teams[team].display_name
      group_id     = local.team_groups[team]
      group_name   = "${module.config.entra_names.team_group_prefix}${team}"
    } if contains(keys(local.team_groups), team)
  }

  databricks_readable = var.databricks_readable
  retry_errors        = concat(module.config.retry.transport, local.retry_not_ready)
}
