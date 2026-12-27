# ストレージを囲む境界（ネットワーク セキュリティ境界）。料金はかからない。
#
# ストレージを「公開しない」だけにすると、ネットワークの外で動くサービス（Foundry、Databricks のサーバーレス）まで断られる。
# 境界で囲む（accessMode を Enforced にする）と、公開しない設定のまま、決めた相手だけを通せる。
# プライベート エンドポイントを通る通信は、境界の決まりの外にあり、今までどおり通る。
locals {
  perimeter_api = "2026-03-01"
}

resource "azapi_resource" "perimeter" {
  type      = "Microsoft.Network/networkSecurityPerimeters@${local.perimeter_api}"
  parent_id = var.resource_group_id
  name      = var.names.perimeter
  location  = var.location
  tags      = var.tags

  body                   = { properties = {} }
  response_export_values = []
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "perimeter_profile" {
  type      = "Microsoft.Network/networkSecurityPerimeters/profiles@${local.perimeter_api}"
  parent_id = azapi_resource.perimeter.id
  name      = "files"

  body                   = { properties = {} }
  response_export_values = []
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "perimeter_rule" {
  for_each = merge({
    for name, source in var.inbound : name => merge({ direction = "Inbound" }, { for key, value in source : key => value if value != null })
    }, {
    # ストレージが、自分の暗号化の鍵を読みに行く先。
    "to-key-vault" = {
      direction                 = "Outbound"
      fullyQualifiedDomainNames = ["${var.names.key_vault}.vault.azure.net"]
    }
  })

  type      = "Microsoft.Network/networkSecurityPerimeters/profiles/accessRules@${local.perimeter_api}"
  parent_id = azapi_resource.perimeter_profile.id
  name      = each.key

  body                   = { properties = each.value }
  response_export_values = []
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "perimeter_storage" {
  type      = "Microsoft.Network/networkSecurityPerimeters/resourceAssociations@${local.perimeter_api}"
  parent_id = azapi_resource.perimeter.id
  name      = "files"

  body = {
    properties = {
      accessMode          = "Enforced"
      privateLinkResource = { id = azapi_resource.storage.id }
      profile             = { id = azapi_resource.perimeter_profile.id }
    }
  }

  response_export_values = []
  retry                  = { error_message_regex = var.retry_errors }

  # 決まりがない境界に入れると、鍵を読めない。
  depends_on = [azapi_resource.perimeter_rule]
}
