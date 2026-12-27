# ポリシー。ALZ ライブラリ（版を固定）と lib/ の定義を alz プロバイダーのデータソースで読み、
# 計算結果を azapi で管理グループに適用する。
#
# - どの管理グループに何を適用するかは、lib/architecture_definitions/（config/management-groups.yaml から生成）
# - ポリシーの増減は、lib/archetype_definitions/ の上書き
# - 費用がかかる機能を有効にする割り当ては、切り替え項目が無効なら割り当てない（settings.tf）
#
# alz プロバイダーの設定（ライブラリの場所）は、呼び出すスタックが行う。

module "config" {
  source     = "../config"
  config_dir = var.config_dir
}

locals {
  hierarchy       = module.config.hierarchies[var.hierarchy]
  location        = module.config.primary_region
  group_id_prefix = "/providers/Microsoft.Management/managementGroups/"
}

data "alz_architecture" "this" {
  name                         = local.hierarchy.architecture_name
  root_management_group_id     = module.config.tenant_id
  location                     = local.location
  policy_default_values        = local.policy_default_values
  policy_assignments_to_modify = local.policy_assignments_to_modify

  # 割り当てないもの（config/policy.yaml）の名前の書き誤りや、ライブラリの更新での改名を見逃すと、
  # 費用のかかる割り当てが、切り替え項目が無効でも入ってしまう。
  lifecycle {
    postcondition {
      condition = length(setsubtract(local.excluded_assignments, flatten([
        for group in self.management_groups : keys(group.policy_assignments)
      ]))) == 0
      error_message = "config/policy.yaml の割り当てのうち、ライブラリにないもの: ${join("、", sort(setsubtract(local.excluded_assignments, flatten([
        for group in self.management_groups : keys(group.policy_assignments)
      ]))))}"
    }
  }
}

# データソースの結果を、リソースごとの一覧に直す。キーは「管理グループ ID/名前」。
locals {
  definitions = merge([
    for group in data.alz_architecture.this.management_groups : {
      for name, content in group.policy_definitions :
      "${group.id}/${name}" => { group_id = group.id, content = jsondecode(content) }
    }
  ]...)

  set_definitions = merge([
    for group in data.alz_architecture.this.management_groups : {
      for name, content in group.policy_set_definitions :
      "${group.id}/${name}" => { group_id = group.id, content = jsondecode(content) }
    }
  ]...)

  library_assignments = merge([
    for group in data.alz_architecture.this.management_groups : {
      for name, content in group.policy_assignments :
      "${group.id}/${name}" => { group_id = group.id, name = name, content = jsondecode(content) }
      if !contains(local.excluded_assignments, name)
    }
  ]...)

  # ライブラリの割り当てと、ハブごとの割り当て（hub-links.tf）。
  assignments = merge(local.hub_link_assignments, {
    for key, item in local.library_assignments : key => {
      group_id = item.group_id
      name     = item.content.name
      identity = try(item.content.identity, null)
      properties = merge(
        {
          # scope は、割り当て先（parent_id）から決まる。
          for property, value in item.content.properties : property => value
          if property != "scope" && value != null
        },
        {
          # 使われないパラメーターを落とす（settings.tf の unused_parameters）。
          for property in ["parameters"] : property => {
            for parameter, value in item.content.properties.parameters : parameter => value
            if !can(regex(local.unused_parameters[item.name], parameter))
          }
          if contains(keys(local.unused_parameters), item.name)
        },
        {
          # ライブラリが「強制しない」（違反を記録するだけ）で割り当てるガードレールを、強制にする
          # （切り替え項目 guardrails_enforced）。
          for property in ["enforcementMode"] : property => "Default"
          if local.toggles.guardrails_enforced && try(item.content.properties.enforcementMode, "") == "DoNotEnforce"
        },
        {
          # 違反したときに利用者が読むメッセージ。ライブラリの文は、強制するかどうかで言い回しを
          # 変えるための印（{enforcementMode}）を持つ。強制するなら must、記録するだけなら should にする。
          for property in ["nonComplianceMessages"] : property => [
            for message in item.content.properties.nonComplianceMessages : merge(message, {
              message = replace(
                message.message, "{enforcementMode}",
                local.toggles.guardrails_enforced || try(item.content.properties.enforcementMode, "") != "DoNotEnforce" ? "must" : "should",
              )
            })
          ]
          if try(length(item.content.properties.nonComplianceMessages), 0) > 0
        },
      )
    }
  })

  # VNet を DDoS 保護プランに関連付ける割り当ての ID に、プランへの参加を許す（settings.tf の ddos_join_assignment_names）。
  # - ネットワークの共同作成者を、プランだけを範囲にして与える（ハブの VNet へのリンクと同じ。hub-links.tf）
  # - IPAM Pool User を、ネットワークの管理（AVNM）を範囲にして与える。VNet の本体は IPAM のプールを指しているので、
  #   書き戻す（PUT）には、プールへの関連付け（ipamPools/associateResourcesToPool/action）が要る（production、2026-12-20）
  ddos_join_roles = {
    (local.hub_link_roles.network) = local.resources.ddos_protection_plan_id
    (local.ipam_pool_user_role)    = local.resources.network_manager_id
  }
  ddos_join_role_assignments = merge([
    for key, item in local.assignments : {
      for role_id, scope in local.ddos_join_roles : "${key}/${role_id}@${scope}" => {
        assignment_key = key
        role_id        = role_id
        scope          = scope
      }
    } if local.ddos_plan_exists && contains(local.ddos_join_assignment_names, lower(item.name))
  ]...)
  ipam_pool_user_role = "7b3e853f-ad5d-4fb5-a7b8-56a3581c7037"

  # 仮想マシンの監視と変更履歴を配る割り当ての ID に、割り当てが指す基盤のリソースを使うロールを、そのリソースだけを
  # 範囲にして与える。ライブラリは、VM Insights のデータ収集ルールへのロールしか出さない。足す前は、修復が
  # 断られた（production、2026-12-20）。どの割り当てかは、名前ではなく、パラメーターがそのリソースを指すかで決める。
  # - マネージド ID オペレーター: Azure Monitor エージェントの ID を、仮想マシンに付ける
  # - 監視の共同作成者: 仮想マシンを、変更履歴のデータ収集ルールに関連付ける
  vm_agent_roles = {
    (local.resources.monitor_agent_identity_id)               = "f1a07417-d97a-45cb-824c-7a7467783830"
    (local.resources.data_collection_rule_ids.changetracking) = "749f88d5-cbae-40b8-bcfc-e573ddc772fa"
  }
  vm_agent_role_assignments = merge([
    for key, item in local.assignments : {
      for scope, role_id in local.vm_agent_roles : "${key}/${role_id}@${scope}" => {
        assignment_key = key
        role_id        = role_id
        scope          = scope
      } if anytrue([for parameter in values(try(item.properties.parameters, {})) : try(parameter.value == scope, false)])
    } if try(item.identity.type, "None") != "None"
  ]...)

  # プライベートエンドポイントの名前を Private DNS ゾーンに登録する割り当ての ID に、Private DNS ゾーンの共同作成者を、
  # ゾーンの置き場所（リソースグループ）を範囲にして与える。
  # ライブラリは、ゾーンごとのロールを、一部のゾーンの分しか出さない（70 個のうち 38 個。Cosmos DB、AI Search、
  # Service Bus、App Service などの分がなく、登録が断られた。2026-12-27）。出す分も、これに含まれるので使わない。
  dns_registration_assignment_name = "Deploy-Private-DNS-Zones"
  dns_registration_role_assignments = {
    for key, item in local.assignments : "${key}/${local.hub_link_roles.zones}@${local.resources.dns_resource_group_id}" => {
      assignment_key = key
      role_id        = local.hub_link_roles.zones
      scope          = local.resources.dns_resource_group_id
    } if item.name == local.dns_registration_assignment_name
  }

  # 修復（DeployIfNotExists、Modify）に必要なロール。割り当てのマネージド ID に与える。
  role_assignments = merge(local.hub_link_role_assignments, local.ddos_join_role_assignments, local.vm_agent_role_assignments, local.dns_registration_role_assignments, {
    for item in data.alz_architecture.this.policy_role_assignments :
    "${item.management_group_id}/${item.policy_assignment_name}/${basename(item.role_definition_id)}@${item.scope}" => {
      assignment_key = "${item.management_group_id}/${item.policy_assignment_name}"
      role_id        = basename(item.role_definition_id)
      scope          = item.scope
    }
    if !contains(local.excluded_assignments, item.policy_assignment_name) && !(
      item.policy_assignment_name == local.dns_registration_assignment_name
      && startswith(lower(item.scope), "${lower(local.resources.dns_resource_group_id)}/")
    )
  })

  # 対象が管理グループのもの。
  role_assignments_on_groups = {
    for key, item in local.role_assignments : key => item
    if startswith(lower(item.scope), lower(local.group_id_prefix))
  }
  # 対象が特定のリソースのもの（ログの保存先、Private DNS ゾーンなど）。
  role_assignments_on_resources = {
    for key, item in local.role_assignments : key => item
    if !startswith(lower(item.scope), lower(local.group_id_prefix))
  }
  # そのうち、ここで割り当てるもの。対象のリソースが、このスタックより先にできているものに限る
  # （settings.tf の resource_groups_ready）。検証用の階層にはサブスクリプションがなく、
  # 修復が動かないので、割り当てない。
  role_assignments_on_ready_resources = {
    for key, item in local.role_assignments_on_resources : key => item
    if var.hierarchy == "root" && anytrue([
      for group_id in local.resource_groups_ready : startswith("${lower(item.scope)}/", "${lower(group_id)}/")
    ])
  }
  # 残りは、対象を作るスタックができたら、resource_groups_ready に足して割り当てる。
  role_assignments_to_create = merge(local.role_assignments_on_groups, local.role_assignments_on_ready_resources)

  # ロール割り当ての名前（GUID）を決めるための名前空間。変えると、割り当てが作り直しになる。
  role_assignment_namespace = "5b0d2c0a-7c0e-4b53-9a50-5e1f2f0c8d37"

  # 管理グループを作った直後は、権限や定義がまだ見えないことがある。
  # 定義が見つからないエラーを待つのは、書き込みだけ（読み取りでも待つと、手で消された定義を作り直せない）。
  retry = {
    error_message_regex = concat(module.config.retry.transport, [
      "AuthorizationFailed",
      "ManagementGroupNotFound",
      "${module.config.retry.on_write}PolicyDefinitionNotFound",
      "${module.config.retry.on_write}PolicySetDefinitionNotFound",
      "PrincipalNotFound",
    ])
    interval_seconds     = 15
    max_interval_seconds = 60
  }
}

resource "azapi_resource" "definition" {
  for_each = local.definitions

  type      = "Microsoft.Authorization/policyDefinitions@2026-07-01"
  parent_id = "${local.group_id_prefix}${each.value.group_id}"
  name      = each.value.content.name

  body = {
    properties = each.value.content.properties
  }

  response_export_values = []
  retry                  = local.retry

  timeouts {
    create = "20m"
  }
}

resource "azapi_resource" "set_definition" {
  for_each = local.set_definitions

  type      = "Microsoft.Authorization/policySetDefinitions@2026-07-01"
  parent_id = "${local.group_id_prefix}${each.value.group_id}"
  name      = each.value.content.name

  body = {
    properties = each.value.content.properties
  }

  response_export_values = []
  retry                  = local.retry

  timeouts {
    create = "20m"
  }

  depends_on = [azapi_resource.definition]
}

resource "azapi_resource" "assignment" {
  for_each = local.assignments

  type      = "Microsoft.Authorization/policyAssignments@2026-07-01"
  parent_id = "${local.group_id_prefix}${each.value.group_id}"
  name      = each.value.name
  location  = local.location

  body = {
    properties = each.value.properties
  }

  dynamic "identity" {
    for_each = try(each.value.identity.type, "None") == "None" ? [] : [each.value.identity]

    content {
      type         = identity.value.type
      identity_ids = identity.value.type == "SystemAssigned" ? null : keys(try(identity.value.userAssignedIdentities, {}))
    }
  }

  # 割り当てるポリシーは、後から変えられない。変わったら作り直す。
  replace_triggers_refs = ["properties.policyDefinitionId"]

  response_export_values = []
  retry                  = local.retry

  timeouts {
    create = "20m"
  }

  depends_on = [azapi_resource.definition, azapi_resource.set_definition]
}

resource "azapi_resource" "role_assignment" {
  for_each = local.role_assignments_to_create

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = each.value.scope
  name      = uuidv5(local.role_assignment_namespace, each.key)

  body = {
    properties = {
      # サブスクリプションより下のスコープでは、Azure はサブスクリプションつきの ID を返す。同じ形で書く
      # （違う形で書くと、毎回「変わった」と判定されて、作り直しになる）。
      roleDefinitionId = "${try(regex("^/subscriptions/[^/]+", each.value.scope), "")}/providers/Microsoft.Authorization/roleDefinitions/${each.value.role_id}"
      principalId      = azapi_resource.assignment[each.value.assignment_key].identity[0].principal_id
      # 必ず書く。apply に使う ID は、割り当て先の種類を明記した割り当てしか作れない。
      principalType = "ServicePrincipal"
    }
  }

  # 割り当て先とロールは、後から変えられない。変わったら作り直す。
  replace_triggers_refs = ["properties.principalId", "properties.roleDefinitionId"]

  response_export_values = []
  retry                  = local.retry

  timeouts {
    create = "20m"
  }
}
