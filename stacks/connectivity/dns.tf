# Private Link 用の Private DNS ゾーン。1 組だけ作り、全リージョンで共有する。
#
# - corp に作った Private Endpoint のレコードは、ポリシー（Deploy-Private-DNS-Zones）がここに登録する。
#   ゾーンの一覧は、そのポリシーが登録先にするものと同じにする（実環境テストが、一致を確かめる）。
# - スポークからの名前解決は、構成で変わる。ファイアウォールがあれば、ゾーンをハブの VNet にリンクし、
#   スポークの DNS をファイアウォールの DNS プロキシに向ける（払い出しが向ける）。なければ、払い出しが、
#   ゾーンをスポークの VNet に直接リンクする。どちらのリンクも、ゾーンにない名前はインターネットの DNS に問い合わせる。

locals {
  # ゾーンの一覧は config/private-dns-zones.yaml にある（払い出しのスタックも、同じ一覧でスポークにリンクする）。
  zones = toset(module.config.private_dns_zone_names)
}

resource "azapi_resource" "dns_group" {
  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription_id
  name      = local.resources.dns_resource_group_name
  location  = local.location
  tags      = local.tags

  depends_on = [azapi_resource_action.provider]
}

resource "azapi_resource" "zone" {
  for_each = local.zones

  type      = "Microsoft.Network/privateDnsZones@2024-06-01"
  parent_id = azapi_resource.dns_group.id
  name      = each.key
  location  = "global"
  tags      = local.tags

  # 作った直後のゾーンは、読み取りが「見つからない」になることがある。待ってやり直す。
  # やり直さないと、ゾーンはあるのに state に入らず、次の apply が「すでにある」で止まる。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, module.config.retry.children, ["ResourceNotFound"]) }
}

# ファイアウォールの DNS プロキシ（と DNS Private Resolver）は、ハブの VNet で名前を引く。
resource "azapi_resource" "hub_zone_link" {
  for_each = local.toggles.firewall ? merge([
    for region, short in local.short : {
      for zone in local.zones : "${region}/${zone}" => { region = region, zone = zone, short = short }
    }
  ]...) : {}

  type      = "Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01"
  parent_id = azapi_resource.zone[each.value.zone].id
  name      = "hub-${each.value.short}"
  location  = "global"
  tags      = local.tags

  body = {
    properties = {
      registrationEnabled = false
      resolutionPolicy    = "NxDomainRedirect"
      virtualNetwork      = { id = azapi_resource.hub[each.value.region].id }
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_vnet_busy, ["ResourceNotFound"]) }
}

# --- カスタムの Private DNS ゾーンの置き場所 -------------------------------------
#
# 払い出しの定義に書いたカスタムのゾーン（private_dns_zones）は、払い出しのスタックが、この
# リソースグループに作る（docs/adr/ADR-0039）。ここでは置き場所だけを作り、vending に、この中だけの
# 権限を渡す。
# - ゾーンとリンクを作るロール（vending_dns）
# - ロールを割り当てる権限。割り当てられるのは、レコードの登録（dns_records）と閲覧者だけ。
#   使う人に、自分のゾーンのレコードを登録させるため
# 渡せる相手とロールは、bootstrap が、このスタックの ID の権限の条件で絞っている。

resource "azapi_resource" "custom_dns_group" {
  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription_id
  name      = local.resources.custom_dns_resource_group_name
  location  = local.location
  tags      = local.tags

  depends_on = [azapi_resource_action.provider]
}

# vending のオブジェクト ID。bootstrap が、このスタックの ID に、読む権限を与えている。
data "azapi_resource" "vending_identity" {
  type                   = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  resource_id            = "${module.config.control_plane.cicd_identity_id_prefix}vending"
  response_export_values = ["properties.principalId"]
}

locals {
  rbac_administrator = "f58310d9-a9f6-439a-9e8d-f62e7b41a168"
  reader             = "acdd72a7-3385-48ef-bd42-f606fba81ae7"

  # vending が、使う人に割り当ててよいロール。
  record_grant_rule = {
    for target in ["Request", "Resource"] : target => join(" AND ", [
      "@${target}[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {${module.config.custom_role_ids.dns_records}, ${local.reader}}",
      "@${target}[Microsoft.Authorization/roleAssignments:PrincipalType] ForAnyOfAnyValues:StringEqualsIgnoreCase {'User', 'Group', 'ServicePrincipal'}",
    ])
  }
  record_grant_condition = join(" AND ", [
    "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (${local.record_grant_rule["Request"]}))",
    "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR (${local.record_grant_rule["Resource"]}))",
  ])

  custom_dns_roles = {
    vending_dns        = { role_id = module.config.custom_role_ids.vending_dns, condition = null }
    rbac_administrator = { role_id = local.rbac_administrator, condition = local.record_grant_condition }
  }
}

resource "azapi_resource" "custom_dns_role" {
  for_each = local.custom_dns_roles

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = azapi_resource.custom_dns_group.id
  # 名前（GUID）は、置き場所とロールから決める。変えると、割り当てが作り直しになる。
  name = uuidv5("8d6c2f4e-1b3a-4e5f-9a7b-2c4d6e8f0a1b", "${azapi_resource.custom_dns_group.id}/${each.key}")

  body = {
    properties = merge(
      {
        # サブスクリプションより下のスコープでは、Azure はサブスクリプションつきの ID を返す。同じ形で書く。
        roleDefinitionId = "${local.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/${each.value.role_id}"
        principalId      = data.azapi_resource.vending_identity.output.properties.principalId
        principalType    = "ServicePrincipal"
      },
      each.value.condition == null ? {} : {
        condition        = each.value.condition
        conditionVersion = "2.0"
      },
    )
  }

  # 割り当て先は更新できない。ID を作り直したときは、割り当ても作り直す。
  replace_triggers_refs = ["properties.principalId"]

  # 作ったばかりのリソースグループが、ロール割り当て側からまだ見えないことがある。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["PrincipalNotFound", "${module.config.retry.on_write}ResourceGroupNotFound", "RoleDefinitionDoesNotExist"])
  }
}
