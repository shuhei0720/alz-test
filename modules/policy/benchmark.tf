# Microsoft Cloud Security Benchmark（MCSB）の、基盤全体の適用除外。
#
# MCSB は Defender for Cloud の推奨事項のもと。ALZ ライブラリが、最上位の管理グループに v1 と v2 を割り当てる。
# その割り当てから、次の 2 つを除外する（ポリシーを選んで除外する。割り当ての全体は除外しない）。
#
# - ALZ の割り当てと同じポリシー（自動）。同じ管理グループのほかの割り当てに入っていて、パラメーターで
#   無効（Disabled）にしていないもの。その管理グループに作る（名前は alz-overlap-<版>）。違反は、ALZ の割り当ての
#   非準拠として出る（同じ違反を、推奨事項と非準拠の 2 か所に出さない）
# - benchmark_exemptions。自動では分からないもの。基盤の設計で決めたもの（config/policy.yaml。基盤の別の
#   仕組みで満たしているもの、廃止された機能など）と、基盤管理者が申請で足したもの（config/settings.yaml）。
#   書いた管理グループ（省略時は最上位）に作る（名前は <名前>-<版>）
#
# 払い出しごとの除外は、stacks/landing-zones/exemptions.tf（利用者の申請）。

locals {
  # MCSB の割り当て。版 => このスタックの割り当てのキー。
  benchmark_assignments = {
    for version, benchmark in module.config.benchmark :
    version => "${local.hierarchy.top_id}/${benchmark.assignment}"
    if contains(keys(local.assignments), "${local.hierarchy.top_id}/${benchmark.assignment}")
  }
  benchmark_names = [for benchmark in module.config.benchmark : benchmark.assignment]
  # 最新の版。ほかの版のポリシーを、すべて含む。
  benchmark_latest = reverse(sort(keys(module.config.benchmark)))[0]

  # Microsoft の組み込みのイニシアティブ。割り当てているものと、MCSB。小文字の ID => ID。
  builtin_initiatives = {
    for id in concat(
      [for item in local.assignments : item.properties.policyDefinitionId],
      [for benchmark in module.config.benchmark : "/providers/Microsoft.Authorization/policySetDefinitions/${benchmark.initiative}"],
    ) : lower(id) => id...
    if startswith(lower(id), "/providers/microsoft.authorization/policysetdefinitions/")
  }
}

data "azapi_resource" "builtin_initiative" {
  for_each = local.builtin_initiatives

  type        = "Microsoft.Authorization/policySetDefinitions@2026-07-01"
  resource_id = each.value[0]

  response_export_values = ["properties.policyDefinitions", "properties.parameters"]
}

locals {
  # イニシアティブの中身。名前（小文字）=> ポリシーの一覧と、パラメーター。ライブラリのものと、組み込みのもの。
  initiatives = merge(
    {
      for item in local.set_definitions : lower(item.content.name) => {
        policies   = item.content.properties.policyDefinitions
        parameters = try(item.content.properties.parameters, {})
      }
    },
    {
      for id, initiative in data.azapi_resource.builtin_initiative : lower(basename(id)) => {
        policies   = initiative.output.properties.policyDefinitions
        parameters = try(initiative.output.properties.parameters, {})
      }
    },
  )

  # パラメーターを指す値（[parameters('名前')]）。
  parameter_reference = "^\\[parameters\\('([^']+)'\\)\\]$"

  # 割り当てごとの、効いているポリシーの定義の名前（小文字）。MCSB の割り当ては除く。
  # 効き目（effect）は、割り当てのパラメーター、イニシアティブの既定値、そのまま書いた値の順に読む。
  # 渡していなければ、ポリシーの定義の既定（無効ではない）とみなす。
  covered = {
    for key, item in local.assignments : key => (
      strcontains(lower(item.properties.policyDefinitionId), "/policysetdefinitions/")
      ? [
        for policy in local.initiatives[lower(basename(item.properties.policyDefinitionId))].policies :
        lower(basename(policy.policyDefinitionId))
        if lower(try(
          tostring(try(
            item.properties.parameters[regex(local.parameter_reference, policy.parameters.effect.value)[0]].value,
            local.initiatives[lower(basename(item.properties.policyDefinitionId))].parameters[regex(local.parameter_reference, policy.parameters.effect.value)[0]].defaultValue,
          )),
          tostring(policy.parameters.effect.value),
          "",
        )) != "disabled"
      ]
      : [
        for name in [lower(basename(item.properties.policyDefinitionId))] : name
        if lower(try(tostring(item.properties.parameters.effect.value), "")) != "disabled"
      ]
    )
    if !contains(local.benchmark_names, item.name)
  }

  # 管理グループごとの、ALZ の割り当てが掛けているポリシー。
  covered_by_group = {
    for group_id, lists in {
      for key, policies in local.covered : local.assignments[key].group_id => policies...
    } : group_id => distinct(flatten(lists))
  }

  # MCSB の版ごとの、ポリシーの定義の名前（小文字）=> 参照 ID。
  benchmark_members = {
    for version, benchmark in module.config.benchmark : version => {
      for policy in local.initiatives[benchmark.initiative].policies :
      lower(basename(policy.policyDefinitionId)) => policy.policyDefinitionReferenceId...
    }
    if contains(keys(local.benchmark_assignments), version)
  }

  # ALZ の割り当てと同じポリシー。管理グループと版ごとに 1 つ。
  overlap_policies = {
    for pair in setproduct(keys(local.covered_by_group), keys(local.benchmark_members)) :
    "${pair[0]}/alz-overlap-${pair[1]}" => {
      group_id = pair[0]
      version  = pair[1]
      policies = sort(distinct(flatten([
        for name in local.covered_by_group[pair[0]] : lookup(local.benchmark_members[pair[1]], name, [])
      ])))
    }
  }
  overlap_exemptions = {
    for key, item in local.overlap_policies : key => merge(item, {
      name        = "alz-overlap-${item.version}"
      category    = "Mitigated"
      description = "ALZ の割り当てと同じポリシー。違反は、ALZ の割り当ての非準拠として出る。"
      latest      = false
      missing     = []
    })
    if length(item.policies) > 0
  }

  # benchmark_exemptions（config/policy.yaml と config/settings.yaml）。管理グループと版ごとに 1 つ。書いたポリシーがない版には作らない。
  # 最新の版には、いつも作る（書いたポリシーが MCSB にない誤りを、下の precondition で知らせるため）。
  listed_exemptions = merge(flatten([
    for item in module.config.benchmark_exemptions : [
      for group in item.management_groups : {
        for version, members in local.benchmark_members :
        "${group == "root" ? local.hierarchy.top_id : local.hierarchy.groups[group].id}/${item.name}-${version}" => {
          group_id    = group == "root" ? local.hierarchy.top_id : local.hierarchy.groups[group].id
          version     = version
          name        = "${item.name}-${version}"
          category    = title(item.category)
          description = item.reason
          policies    = sort(distinct(flatten([for name in item.policies : lookup(members, name, [])])))
          latest      = version == local.benchmark_latest
          missing     = [for name in item.policies : name if !contains(keys(members), name)]
        }
        if version == local.benchmark_latest || anytrue([for name in item.policies : contains(keys(members), name)])
      }
    ]
  ])...)
}

resource "azapi_resource" "benchmark_exemption" {
  for_each = merge(local.overlap_exemptions, local.listed_exemptions)

  type      = "Microsoft.Authorization/policyExemptions@2026-01-01-preview"
  parent_id = "${local.group_id_prefix}${each.value.group_id}"
  name      = each.value.name

  body = {
    properties = {
      policyAssignmentId           = azapi_resource.assignment[local.benchmark_assignments[each.value.version]].id
      exemptionCategory            = each.value.category
      displayName                  = each.value.name
      description                  = each.value.description
      policyDefinitionReferenceIds = each.value.policies
    }
  }

  response_export_values = []
  # 作ったばかりの割り当ては、見えるまで少し時間がかかる。
  retry = merge(local.retry, {
    error_message_regex = concat(local.retry.error_message_regex, ["PolicyAssignmentNotFound"])
  })

  timeouts {
    create = "20m"
  }

  lifecycle {
    precondition {
      condition     = !each.value.latest || length(each.value.missing) == 0
      error_message = "benchmark_exemptions（${each.value.name}。config/policy.yaml か config/settings.yaml）に、MCSB にないポリシーがあります: ${join("、", each.value.missing)}"
    }
    # 参照 ID が空だと、MCSB の割り当ての全体を除外してしまう。
    precondition {
      condition     = length(each.value.policies) > 0
      error_message = "適用除外 ${each.value.name} に、除外するポリシーがありません。"
    }
  }
}

# --- 基盤用サブスクリプションの、自動で割り当てられた MCSB を消す ---------------------
#
# Defender for Cloud は、上の管理グループに MCSB の割り当てがないサブスクリプションに、MCSB を自動で割り当てる
# （SecurityCenterBuiltIn）。基盤を削除すると、最上位の管理グループの割り当てもなくなるので、デプロイし直すとき、
# このスタックより先に動く management と connectivity が Defender のプランを有効にした時点で、作られることがある。
# 残ると、同じ推奨事項を二重に評価し、基盤全体の適用除外も効かない。
# 最上位に MCSB を割り当てた後に、1 回だけ消す。管理グループに割り当てがあれば、Defender for Cloud は作り直さない。
# なければ、何もしない（Azure は 204 を返す）。消すのは、このスタックの ID（最上位の管理グループで、ポリシーの
# 共同作成者）。払い出したサブスクリプションの分は、払い出しのスタックが消す（modules/subscription-settings）。
resource "azapi_resource_action" "platform_default_benchmark_off" {
  for_each = var.hierarchy == "root" ? module.config.subscriptions : {}

  type        = "Microsoft.Authorization/policyAssignments@2026-07-01"
  resource_id = "/subscriptions/${each.value}/providers/Microsoft.Authorization/policyAssignments/SecurityCenterBuiltIn"
  method      = "DELETE"

  retry = local.retry

  depends_on = [azapi_resource.assignment]
}
