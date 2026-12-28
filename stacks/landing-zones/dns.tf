# カスタムの Private DNS ゾーン（定義の private_dns_zones）。
#
# - 接続用サブスクリプションの専用のリソースグループ（接続のスタックが作る）に作る。利用者のサブスクリプションには、
#   サービスが作るもの以外のゾーンを置けない（ポリシー Deny-Spoke-Dns-Zones。docs/adr/ADR-0039）
# - すべてのハブの VNet と、この払い出しの VNet にリンクする
# - 使う人のうち、所有者と共同作成者には、レコードの登録（dns_records）を、閲覧者には閲覧者を、ゾーンごとに割り当てる
# - 名前の重なり（ほかの払い出しのゾーン、基盤の共有のゾーン）は、alzkit validate が確かめる
# - ゾーンを消すと、レコードも消える。申請では消せない。消すときは、基盤管理者が
#   config/destroy-allowlist.yaml に書いてから、定義から外す

locals {
  custom_dns_zones = toset(try(local.definition.private_dns_zones, []))

  custom_dns_links = merge(
    {
      for pair in setproduct(local.custom_dns_zones, keys(local.resources.network_regions)) :
      "${pair[0]}/hub-${module.config.regions[pair[1]].short_name}" => {
        zone       = pair[0]
        name       = "hub-${module.config.regions[pair[1]].short_name}"
        network_id = local.resources.network_regions[pair[1]].hub_virtual_network_id
      }
    },
    {
      for pair in setproduct(local.custom_dns_zones, keys(local.networks)) :
      "${pair[0]}/${var.name}-${local.networks[pair[1]].short}" => {
        zone       = pair[0]
        name       = "${var.name}-${local.networks[pair[1]].short}"
        network_id = azapi_resource.network[pair[1]].id
      }
    },
  )

  # 使う人のロールから、ゾーンでのロール。同じ相手に同じロールを 2 回割り当てないよう、相手とロールでまとめる。
  custom_dns_role_ids = {
    owner       = module.config.custom_role_ids.dns_records
    contributor = module.config.custom_role_ids.dns_records
    reader      = local.role_ids.reader
  }
  # キーは、ゾーン、相手（使う人のキーの前半。オブジェクト ID、team:<チーム>、app:<チーム>/<アプリ>）、ゾーンでのロール。
  custom_dns_grant_list = flatten([
    for zone in local.custom_dns_zones : [
      for key, item in local.access : {
        key            = "${zone}/${trimsuffix(key, "/${item.role}")}/${local.custom_dns_role_ids[item.role]}"
        zone           = zone
        principal_id   = item.principal_id
        principal_type = item.principal_type
        role_id        = local.custom_dns_role_ids[item.role]
      }
    ]
  ])
  custom_dns_grants = {
    for key, items in { for item in local.custom_dns_grant_list : item.key => item... } : key => items[0]
  }
  connectivity = "/subscriptions/${module.config.subscriptions.connectivity}"
}

resource "azapi_resource" "custom_dns_zone" {
  for_each = local.custom_dns_zones

  type      = "Microsoft.Network/privateDnsZones@2024-06-01"
  parent_id = local.resources.custom_dns_resource_group_id
  name      = each.key
  location  = "global"
  # どの払い出しのゾーンかを、ポータルの台帳が読む。
  tags = merge(local.tags, { landing_zone = var.name })

  # 作った直後のゾーンは、読み取りが「見つからない」になることがある。待ってやり直す。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, module.config.retry.children, ["ResourceNotFound"]) }
}

resource "azapi_resource" "custom_dns_link" {
  for_each = local.custom_dns_links

  type      = "Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01"
  parent_id = azapi_resource.custom_dns_zone[each.value.zone].id
  name      = each.value.name
  location  = "global"
  tags      = local.tags

  body = {
    properties = {
      registrationEnabled = false
      virtualNetwork      = { id = each.value.network_id }
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_network_busy) }
}

resource "azapi_resource" "custom_dns_access" {
  for_each = local.custom_dns_grants

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = azapi_resource.custom_dns_zone[each.value.zone].id
  name      = uuidv5(local.assignment_namespace, "${var.name}/dns/${each.key}")

  body = {
    properties = {
      # サブスクリプションより下のスコープでは、Azure はサブスクリプションつきの ID を返す。同じ形で書く。
      roleDefinitionId = "${local.connectivity}/providers/Microsoft.Authorization/roleDefinitions/${each.value.role_id}"
      principalId      = each.value.principal_id
      principalType    = each.value.principal_type
    }
  }

  # 割り当て先は更新できない。
  replace_triggers_refs = ["properties.principalId"]

  retry = { error_message_regex = concat(module.config.retry.transport, ["PrincipalNotFound"]) }
}
