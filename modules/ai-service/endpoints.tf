# 入口。どの部品も、プライベートエンドポイントからだけ使える。

locals {
  data_endpoints = {
    key-vault = { id = azapi_resource.key_vault.id, group = "vault", zones = ["privatelink.vaultcore.azure.net"] }
    storage   = { id = azapi_resource.storage.id, group = "blob", zones = ["privatelink.blob.core.windows.net"] }
    cosmos    = { id = azapi_resource.cosmos.id, group = "Sql", zones = ["privatelink.documents.azure.com"] }
    search    = { id = azapi_resource.search.id, group = "searchService", zones = ["privatelink.search.windows.net"] }
  }
}

module "data_endpoint" {
  source   = "../private-endpoint"
  for_each = local.data_endpoints

  name              = "${var.name}-ai-${each.key}-${var.short_name}"
  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags
  subnet_id         = var.subnet_ids.endpoints
  target_id         = each.value.id
  group             = each.value.group
  dns_zone_ids      = [for zone in each.value.zones : var.dns_zone_ids[zone]]
  retry_errors      = var.retry_errors
}

module "foundry_endpoint" {
  source = "../private-endpoint"

  name              = "${var.name}-ai-foundry-${var.short_name}"
  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags
  subnet_id         = var.subnet_ids.endpoints
  target_id         = azapi_resource.foundry.id
  group             = "account"
  dns_zone_ids = [
    for zone in ["privatelink.cognitiveservices.azure.com", "privatelink.openai.azure.com", "privatelink.services.ai.azure.com"] :
    var.dns_zone_ids[zone]
  ]
  retry_errors = var.retry_errors
}
