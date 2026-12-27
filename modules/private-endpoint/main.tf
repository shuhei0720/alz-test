# プライベートエンドポイント 1 つと、その名前の登録。
#
# 名前の登録は、ポリシー（Deploy-Private-DNS-Zones）に任せず、ここで書く。ポリシーの登録は、いつになるか
# 決まっていないので、その間に使う側（Foundry のプロジェクトなど）が、名前を引けずに失敗するため。
# ポリシーが先に登録していることもある（実環境で確認）。同じ名前（deployedByPolicy）に、あってもなくても
# 同じように書く（azapi_resource は、もうあるものを作れずに失敗するので、操作として書く）。
# 消すときは、プライベートエンドポイントと一緒に消える。

resource "azapi_resource" "endpoint" {
  type      = "Microsoft.Network/privateEndpoints@2026-03-01"
  parent_id = var.resource_group_id
  name      = "pe-${var.name}"
  location  = var.location
  tags      = var.tags

  body = {
    properties = {
      subnet                     = { id = var.subnet_id }
      customNetworkInterfaceName = "nic-${var.name}"
      privateLinkServiceConnections = [{
        name       = var.group
        properties = { privateLinkServiceId = var.target_id, groupIds = [var.group] }
      }]
    }
  }

  response_export_values = []
  # 同じサブネットへの変更は、1 つずつ。相手が、ほかの変更の途中だと断られるので、待ってやり直す。
  locks = [var.subnet_id]
  retry = { error_message_regex = concat(var.retry_errors, local.retry_busy) }

  # 相手（Cosmos DB など）によっては、10 分を超える（実環境で確認）。
  timeouts {
    create = "60m"
    delete = "60m"
  }
}

resource "azapi_resource_action" "dns" {
  type        = "Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2026-03-01"
  resource_id = "${azapi_resource.endpoint.id}/privateDnsZoneGroups/deployedByPolicy"
  method      = "PUT"

  body = {
    properties = {
      privateDnsZoneConfigs = [
        for id in var.dns_zone_ids : { name = replace(basename(id), ".", "-"), properties = { privateDnsZoneId = id } }
      ]
    }
  }

  response_export_values = []
  retry                  = { error_message_regex = concat(var.retry_errors, local.retry_busy) }
}

locals {
  retry_busy = ["AnotherOperationInProgress", "RetryableError", "ProvisioningStateInvalid", "IsNotSucceeded"]
}

output "ready" {
  description = "名前の登録まで済んだことの印。使う側が、これを待つ。"
  value       = azapi_resource_action.dns.id
}
