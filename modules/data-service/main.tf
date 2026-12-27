# データの共有サービス、または、払い出し 1 つに専用の一式（docs/adr/ADR-0054-data-service.md）。
#
# - 中心は Microsoft Fabric の容量（計算の大きさ）。データの置き場所（OneLake）、取り込み、加工、
#   データウェアハウス、レポートが、この容量の上で動く
# - チームごとに、ワークスペースを 1 つ作り、チームのグループを管理者にする。中に作るもの（レイクハウス、
#   ノートブック、レポートなど）は、チームのもの。基盤は触らない
# - Fabric は SaaS で、VNet の中には置けない。使えるのは、Entra ID でサインインしたチームのメンバーだけ
#
# ワークスペースとその権限は、Azure Resource Manager では作れない。Microsoft の fabric プロバイダーで作る。

locals {
  # 小文字の英数字だけ。Fabric の画面にも、この名前で出る。名前は、リージョンの中で（ほかの会社とも）重ねられないので、
  # リソースグループから決まる番号を付ける。
  capacity_name = "fabric${replace(var.name, "-", "")}${substr(sha256(lower(var.resource_group_id)), 0, 8)}"

  # ロール割り当ての名前（GUID）を決めるための名前空間。変えると、割り当てが作り直しになる。
  assignment_namespace = "5d1f8c0a-3b8e-4f1b-9a5e-2f6d6b0c7e14"
  contributor          = "b24988ac-6180-42a0-ab88-20f7382dd24c"

  # 平日だけ動かすときの、動かす時刻と止める時刻。止めるほうは毎日。土日に作ったり、手で動かしたりしても、
  # その日のうちに止まる（もう止まっていれば、何も起きない）。
  weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
  schedule = var.hours == null ? {} : {
    resume  = { hour = var.hours.start, action = "動かす", days = local.weekdays }
    suspend = { hour = var.hours.stop, action = "止める", days = concat(local.weekdays, ["Saturday", "Sunday"]) }
  }
}

resource "azapi_resource" "capacity" {
  type      = "Microsoft.Fabric/capacities@2023-11-01"
  parent_id = var.resource_group_id
  name      = local.capacity_name
  location  = var.location
  tags      = var.tags

  body = {
    sku        = { name = var.capacity, tier = "Fabric" }
    properties = { administration = { members = [var.administrator_id] } }
  }

  response_export_values = []
  retry                  = { error_message_regex = var.retry_errors }
}

# --- 平日だけ動かす -------------------------------------------------------------

# 止めているあいだは、容量の料金がかからない（保存しているデータの料金だけ）。
# 決まった時刻に、容量を動かす・止める。容量だけを変えられるマネージド ID で呼ぶ。
resource "azapi_resource" "schedule" {
  for_each = local.schedule

  type      = "Microsoft.Logic/workflows@2019-05-01"
  parent_id = var.resource_group_id
  name      = "logic-${var.name}-fabric-${each.key}"
  location  = var.location
  tags      = var.tags

  identity {
    type = "SystemAssigned"
  }

  body = {
    properties = {
      state = "Enabled"
      definition = {
        "$schema"      = "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#"
        contentVersion = "1.0.0.0"
        triggers = {
          schedule = {
            type = "Recurrence"
            recurrence = {
              frequency = "Week"
              interval  = 1
              timeZone  = "Tokyo Standard Time"
              # 過去の日時を書く。書かないと、作った直後にも 1 回動く。
              startTime = "2026-01-05T00:00:00"
              schedule = {
                weekDays = each.value.days
                hours    = [each.value.hour]
                minutes  = [0]
              }
            }
          }
        }
        actions = {
          (each.key) = {
            type     = "Http"
            runAfter = {}
            inputs = {
              method = "POST"
              uri    = "https://management.azure.com${azapi_resource.capacity.id}/${each.key}?api-version=2023-11-01"
              authentication = {
                type     = "ManagedServiceIdentity"
                audience = "https://management.azure.com/"
              }
            }
          }
        }
      }
    }
  }

  response_export_values = ["identity.principalId"]
  retry                  = { error_message_regex = var.retry_errors }
}

# 容量を動かす・止めるだけの組み込みロールはない。範囲を、この容量 1 つに絞る。
resource "azapi_resource" "schedule_role" {
  for_each = local.schedule

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = azapi_resource.capacity.id
  name      = uuidv5(local.assignment_namespace, "${azapi_resource.schedule[each.key].id}/capacity")

  body = {
    properties = {
      roleDefinitionId = "${var.subscription}/providers/Microsoft.Authorization/roleDefinitions/${local.contributor}"
      principalId      = azapi_resource.schedule[each.key].output.identity.principalId
      principalType    = "ServicePrincipal"
      description      = "決まった時刻に、データの容量を${each.value.action}。"
    }
  }

  replace_triggers_refs = ["properties.principalId"]
  retry                 = { error_message_regex = concat(var.retry_errors, ["PrincipalNotFound"]) }
}

# --- チームのワークスペース -------------------------------------------------------

# Fabric の中での容量の ID（Azure のリソース ID とは別の GUID）。
data "fabric_capacity" "this" {
  count = var.fabric_readable ? 1 : 0

  display_name = local.capacity_name

  depends_on = [azapi_resource.capacity]
}

# 作ったときの ID を控える。PR の plan は Fabric を読めないので、控えた値で比べる。
resource "terraform_data" "capacity_id" {
  input = one(data.fabric_capacity.this[*].id)

  lifecycle {
    ignore_changes       = [input]
    replace_triggered_by = [azapi_resource.capacity.id]
  }
}

# 名前はテナントで 1 つなので、払い出しの名前を付ける。
resource "fabric_workspace" "team" {
  for_each = var.teams

  display_name = "${each.value.display_name} (${var.name})"
  description  = "チーム ${each.value.display_name} のデータの場所。基盤が作った。中身は、チームが自由に作る。"
  capacity_id  = terraform_data.capacity_id.output

  # 容量を止めているあいだも、差分を調べられるようにする。
  skip_capacity_state_validation = true

  depends_on = [azapi_resource.capacity]
}

resource "fabric_workspace_role_assignment" "team" {
  for_each = var.teams

  workspace_id = fabric_workspace.team[each.key].id
  role         = "Admin"
  principal    = { id = each.value.group_id, type = "Group" }
}
