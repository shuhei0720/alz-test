# 管理グループの階層 1 つと、基盤用サブスクリプションの配置。
#
# - 階層の形は config/management-groups.yaml で決める
# - 本番の階層（<root_id> の下）と検証用の階層（<root_id>-canary の下）は、同じ構成になる。
#   どちらを作るかは、呼び出すスタックが hierarchy で決める
# - 最上位の管理グループは種まきが作る。ここでは、その下だけを作る
# - 基盤用サブスクリプションを置くのは、本番の階層だけ
#
# 削除すると、サブスクリプションは既定の配置先（最上位の管理グループ）へ戻る。

module "config" {
  source     = "../config"
  config_dir = var.config_dir
}

locals {
  # この階層の管理グループ。キーは管理グループの ID。
  groups = { for group in values(module.config.hierarchies[var.hierarchy].groups) : group.id => group }

  # 親を先に作る必要がある。深さごとにリソースを分け、浅いほうから順に作る。
  groups_by_level = {
    for level in [1, 2] : level => {
      for id, group in local.groups : id => group if group.level == level
    }
  }

  # 基盤用サブスクリプションの配置。キーは設定上の名前（management など）。
  placements = merge([
    for id, group in local.groups : {
      for name, subscription_id in group.subscriptions : name => {
        group_id        = id
        subscription_id = subscription_id
      }
    }
  ]...)

  group_type      = "Microsoft.Management/managementGroups@2023-04-01"
  group_id_prefix = "/providers/Microsoft.Management/managementGroups/"

  # 管理グループは、作成・削除の直後に、まわりの操作が一時的に失敗することがある。
  retry = {
    error_message_regex = concat(module.config.retry.transport, [
      # 削除した直後に同じ名前で作り直すと、作成者へのロール割り当てに失敗することがある
      "could not be reconciled",
      "MalformedRoleAssignmentRequest",
      # 親を作った直後は、子から親がまだ見えないことがある
      "ParentManagementGroupNotFound",
      "does not exist",
      # 子を消した直後は、親にまだ子が残って見えることがある
      "has child",
      "contains child",
      # 権限の伝搬待ち
      "AuthorizationFailed",
    ])
    interval_seconds     = 15
    max_interval_seconds = 60
  }
}

resource "azapi_resource" "level_1" {
  for_each = local.groups_by_level[1]

  type      = local.group_type
  parent_id = "/"
  name      = each.key

  body = {
    properties = {
      displayName = each.value.display_name
      details = {
        parent = { id = "${local.group_id_prefix}${each.value.parent_id}" }
      }
    }
  }

  retry = local.retry

  timeouts {
    create = "30m"
    delete = "30m"
  }
}

resource "azapi_resource" "level_2" {
  for_each = local.groups_by_level[2]

  type      = local.group_type
  parent_id = "/"
  name      = each.key

  body = {
    properties = {
      displayName = each.value.display_name
      details = {
        parent = { id = "${local.group_id_prefix}${each.value.parent_id}" }
      }
    }
  }

  retry = local.retry

  timeouts {
    create = "30m"
    delete = "30m"
  }

  depends_on = [azapi_resource.level_1]
}

# 基盤用サブスクリプションを、決まった管理グループに置く。
# 削除すると、サブスクリプションは既定の配置先（最上位の管理グループ）へ戻る。
resource "azapi_resource" "placement" {
  for_each = local.placements

  type      = "Microsoft.Management/managementGroups/subscriptions@2023-04-01"
  parent_id = "${local.group_id_prefix}${each.value.group_id}"
  name      = each.value.subscription_id

  body = {}

  retry = local.retry

  depends_on = [azapi_resource.level_1, azapi_resource.level_2]
}
