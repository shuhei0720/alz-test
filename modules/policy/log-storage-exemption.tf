# ログを書き込むストレージのリソースグループを、ガードレールの
# 「信頼済みの Azure サービスの例外を拒否する」から外す（本番の階層だけ）。ADR-0041、ADR-0042。
#
# - 運用ログのリソースグループ: VNet フローログ（Network Watcher）の書き込み先
# - ログの書き出し先のリソースグループ: ワークスペースの書き出し（Log Analytics）の書き込み先
#
# どちらのサービスも、ストレージのファイアウォールの例外「信頼済みの Azure サービス」
# （networkAcls.bypass = AzureServices）がないと書き込めない（フローログは StorageCannotBeReached。
# どちらも実環境で確かめた）。Enforce-GR-Storage0 は、この例外を拒否する（Deny-Storage-NetworkAclsBypass。
# 許すのは None だけ）。外すのは、この 1 本だけ。公開アクセスの無効化、共有キーの禁止など、
# ほかのガードレールはそのまま効く。
#
# リソースグループは、このスタックより先に、管理のスタックと書き出し先のスタックが作っている。
# ストレージより先に置く（ストレージを足すのは、この除外が入ってから。ADR-0041 の「入れる順番」）。

locals {
  log_storage_exemptions = var.hierarchy == "root" ? {
    logs = {
      scope        = local.resources.logs_resource_group_id
      name         = "log-storage-trusted-services"
      display_name = "ログの保存先のストレージへの、信頼済みの Azure サービスからの書き込み"
      description  = "VNet フローログ（Network Watcher）は、信頼済みの Azure サービスの例外がないと書き込めない。公開アクセスは無効、共有キーは禁止のまま（ADR-0041）。"
    }
    archive = {
      scope        = local.resources.log_archive_resource_group_id
      name         = "log-archive-trusted-services"
      display_name = "ログの書き出し先のストレージへの、信頼済みの Azure サービスからの書き込み"
      description  = "ワークスペースの書き出し（Log Analytics）は、信頼済みの Azure サービスの例外がないと書き込めない。公開アクセスは無効、共有キーは禁止のまま（ADR-0042）。"
    }
  } : {}
}

resource "azapi_resource" "log_storage_exemption" {
  for_each = local.log_storage_exemptions

  type      = "Microsoft.Authorization/policyExemptions@2026-01-01-preview"
  parent_id = each.value.scope
  name      = each.value.name

  body = {
    properties = {
      policyAssignmentId           = azapi_resource.assignment["${local.hierarchy.groups["platform"].id}/Enforce-GR-Storage0"].id
      exemptionCategory            = "Mitigated"
      displayName                  = each.value.display_name
      description                  = each.value.description
      policyDefinitionReferenceIds = ["Deny-Storage-NetworkAclsBypass"]
    }
  }

  response_export_values = []
  retry = merge(local.retry, {
    error_message_regex = concat(local.retry.error_message_regex, ["PolicyAssignmentNotFound"])
  })
}
