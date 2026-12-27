# ポリシーの適用除外。定義の exemptions と、基盤が作るサービスに要るもの（services.tf）。
#
# - 期限は任意。書いたものは、期限の日の終わり（協定世界時）まで効き、過ぎたら次の実行で消す。
#   書いていないものは、定義から外すまで効く
# - 対象の割り当ては <管理グループ>/<割り当ての名前> で書く。ない割り当てや、割り当てにないポリシーを書くと、
#   plan が失敗する（マージの前に分かる）
# - 割り当ての代わりに、MCSB のポリシー（mcsb。Defender for Cloud の推奨事項のもと）を書いたものは、
#   MCSB の割り当て（最上位の v1 と v2）に、まとめて掛ける。Azure の名前は <名前>-<版>
# - 廃止した払い出しには作らない（廃止用の管理グループには、元の割り当てが掛からない）
# - 基盤を削除しているあいだ（var.platform_deployed が false）は作らない。対象の割り当てがないので、読めない
#
# 作れるのは、払い出し用の ID だけ。サブスクリプションの所有者（利用者）は、管理グループの割り当てを
# 適用除外の対象に指定できないので、自分では作れない（docs/adr/ADR-0033-users-own-their-subscription.md）。
# Python の alzkit.exemptions（active、expanded）、alzkit.naming.landing_zone と同じ規則。

locals {
  hierarchy = module.config.hierarchies["root"]

  # 効いているもの。期限のないものは、遠い先の日付と比べる（いつも効く）。
  active = [
    for item in concat(try(local.definition.exemptions, []), local.service_exemptions) : item
    if var.platform_deployed && !try(local.definition.decommissioned, false) && timecmp(plantimestamp(), try("${item.expires}T23:59:59Z", "9999-12-31T23:59:59Z")) < 0
  ]

  # どれにも共通する中身。定義に書いた名前 => 範囲、区分、理由、期限。
  common = {
    for item in local.active : item.name => {
      # 範囲。サブスクリプションの全体か、リソースグループか、その中のリソース 1 つ。
      scope = join("", [
        local.subscription,
        try("/resourceGroups/${item.resource_group}", ""),
        try("/providers/${item.resource}", ""),
      ])
      category   = title(item.category)
      reason     = item.reason
      expires_on = try("${item.expires}T23:59:59Z", null)
    }
  }

  # 割り当てを書いたもの。
  assigned = {
    for item in local.active : item.name => merge(local.common[item.name], {
      # 割り当ての管理グループ。root は、最上位の管理グループ。
      assignment_id = join("/", [
        startswith(item.assignment, "root/") ? local.hierarchy.top_resource_id : local.hierarchy.groups[split("/", item.assignment)[0]].resource_id,
        "providers/Microsoft.Authorization/policyAssignments",
        split("/", item.assignment)[1],
      ])
      policies = try(item.policies, null)
      latest   = false
      missing  = []
    }) if try(item.assignment, null) != null
  }
  assigned_ids = toset([for item in local.assigned : item.assignment_id])

  # MCSB のポリシーを書いたもの。
  benchmarked = [for item in local.active : item if try(item.mcsb, null) != null]
  # MCSB の割り当て。版 => ID。
  benchmark_ids = {
    for version, benchmark in module.config.benchmark :
    version => "${local.hierarchy.top_resource_id}/providers/Microsoft.Authorization/policyAssignments/${benchmark.assignment}"
  }
  # 最新の版。ほかの版のポリシーを、すべて含む。
  benchmark_latest = reverse(sort(keys(module.config.benchmark)))[0]
}

# MCSB のイニシアティブ。書いたポリシーが、どの版に、どの参照 ID で入っているかを読む。
data "azapi_resource" "benchmark" {
  for_each = length(local.benchmarked) > 0 ? module.config.benchmark : {}

  type        = "Microsoft.Authorization/policySetDefinitions@2026-07-01"
  resource_id = "/providers/Microsoft.Authorization/policySetDefinitions/${each.value.initiative}"

  response_export_values = ["properties.policyDefinitions"]
}

locals {
  # 版ごとの、ポリシーの定義の名前（GUID、小文字）=> 参照 ID。
  benchmark_members = {
    for version, initiative in data.azapi_resource.benchmark : version => {
      for policy in initiative.output.properties.policyDefinitions :
      lower(reverse(split("/", policy.policyDefinitionId))[0]) => policy.policyDefinitionReferenceId...
    }
  }

  # 版ごとに 1 つ。書いたポリシーがない版には作らない。最新の版には、いつも作る
  # （書いたポリシーが MCSB にない誤りを、下の precondition で知らせるため）。
  benchmark_exemptions = merge([
    for item in local.benchmarked : {
      for version, members in local.benchmark_members : "${item.name}-${version}" => merge(local.common[item.name], {
        assignment_id = local.benchmark_ids[version]
        policies      = sort(distinct(flatten([for guid in item.mcsb : lookup(members, lower(guid), [])])))
        latest        = version == local.benchmark_latest
        missing       = [for guid in item.mcsb : guid if !contains(keys(members), lower(guid))]
      })
      if version == local.benchmark_latest || anytrue([for guid in item.mcsb : contains(keys(members), lower(guid))])
    }
  ]...)

  exemptions = merge(local.assigned, local.benchmark_exemptions)
}

# 対象の割り当て。ない割り当てを書いていると、ここで plan が失敗する。
data "azapi_resource" "exempted_assignment" {
  for_each = setunion(local.assigned_ids, length(local.benchmarked) > 0 ? values(local.benchmark_ids) : [])

  type        = "Microsoft.Authorization/policyAssignments@2026-07-01"
  resource_id = each.key

  response_export_values = ["properties.policyDefinitionId"]
}

# 割り当てているイニシアティブ。中のポリシーを選んで除外するとき（policies）に、その名前を確かめるために読む。
data "azapi_resource" "exempted_initiative" {
  for_each = {
    for id, assignment in data.azapi_resource.exempted_assignment :
    id => assignment.output.properties.policyDefinitionId
    if contains(local.assigned_ids, id) && strcontains(lower(assignment.output.properties.policyDefinitionId), "/policysetdefinitions/")
  }

  type        = "Microsoft.Authorization/policySetDefinitions@2026-07-01"
  resource_id = each.value

  response_export_values = ["properties.policyDefinitions"]
}

locals {
  # 割り当てごとの、選んで除外できるポリシーの名前。ポリシー 1 つだけの割り当てでは、空。
  exemptable_policies = {
    for id in local.assigned_ids :
    id => try(sort(data.azapi_resource.exempted_initiative[id].output.properties.policyDefinitions[*].policyDefinitionReferenceId), [])
  }
}

resource "azapi_resource" "exemption" {
  for_each = local.exemptions

  type      = "Microsoft.Authorization/policyExemptions@2026-01-01-preview"
  parent_id = each.value.scope
  name      = each.key

  body = {
    properties = merge(
      {
        policyAssignmentId = data.azapi_resource.exempted_assignment[each.value.assignment_id].id
        exemptionCategory  = each.value.category
        displayName        = each.key
        description        = each.value.reason
      },
      # 期限を書いていなければ、期限なし。
      each.value.expires_on == null ? {} : { expiresOn = each.value.expires_on },
      # 省略すると、割り当ての全体を除外する。
      each.value.policies == null ? {} : { policyDefinitionReferenceIds = each.value.policies },
    )
  }

  # 割り当ては、その管理グループの下にある範囲にしか指定できない。置いてから作る。
  depends_on = [azapi_resource.placement]

  # 置いたばかりのサブスクリプションと、与えたばかりの権限は、反映されるまで少し時間がかかる。
  # 管理グループの階層は、Azure が最長 30 分覚えている（Microsoft の文書）ので、30 分まで待つ。
  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, [
      "LinkedAuthorizationFailed",
      "is not at or under the policy assignment scope",
    ])
  }

  timeouts {
    create = "30m"
    update = "30m"
  }

  lifecycle {
    precondition {
      condition     = length(setsubtract(coalesce(each.value.policies, []), try(local.exemptable_policies[each.value.assignment_id], each.value.policies))) == 0
      error_message = "適用除外 ${each.key} の policies に、割り当てにない名前があります。書ける名前（ポリシー 1 つだけの割り当てには、ない）:\n${join("\n", try(local.exemptable_policies[each.value.assignment_id], []))}"
    }
    precondition {
      condition     = !each.value.latest || length(each.value.missing) == 0
      error_message = "適用除外 ${each.key} の mcsb に、MCSB にないポリシーがあります: ${join("、", each.value.missing)}"
    }
  }
}
