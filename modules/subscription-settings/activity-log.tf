# アクティビティログ（サブスクリプションでの操作と、Azure からの知らせの記録）を、運用ログの保存先へ送る。
# このログの取り込みと、90 日までの保持には、費用が掛からない。
#
# 送り先のワークスペースは管理用サブスクリプションにある。接続用と払い出しのスタックの ID には、
# 送り先に指定するための操作だけを持つロールを与えている（stacks/bootstrap/roles.tf の log_destination）。
#
# 置くときは上書き（PUT）、削除のときは DELETE を送るだけにして、Terraform に現状を読ませない。
# この設定は、置いても、消しても、変えても、Azure が最大で 30 分ほど古い内容を返すことがある。
# 現状を読んでから作る書き方（azapi_resource）だと、削除のすぐあとに作り直すときに
# 「すでにある」と誤って失敗する（docs/adr/ADR-0029-subscription-settings-by-terraform.md）。
# 設定が外から変えられていないかは、plan ではなく、毎日の実環境テストで確かめる。
# 置き直すときは、main.tf の placement を上げる。

locals {
  activity_log_setting_id = "${var.subscription_id}/providers/Microsoft.Insights/diagnosticSettings/${local.names.activity_log_setting_name}"

  # Azure が返す順に並べる。
  activity_log_categories = [
    "Administrative",
    "Security",
    "ServiceHealth",
    "Alert",
    "Recommendation",
    "Policy",
    "Autoscale",
    "ResourceHealth",
  ]
}

resource "azapi_resource_action" "activity_log" {
  for_each = toset([local.placement])

  type        = "Microsoft.Insights/diagnosticSettings@2021-05-01-preview"
  resource_id = local.activity_log_setting_id
  method      = "PUT"

  body = {
    properties = {
      workspaceId = local.workspace
      logs = [
        for category in local.activity_log_categories : { category = category, enabled = true }
      ]
    }
  }

  # このスタックの ID へのロールの割り当て（bootstrap スタック）は、効くまでに数分かかることがある。
  # 同じ送り先で別の名前の設定を消した直後は、まだその設定が見えている窓口に当たると
  # 「送り先がすでに使われている」と断られる。やり直すと、別の窓口に当たって通る。
  retry = {
    error_message_regex = distinct(concat(
      module.config.retry.transport, var.retry_errors, ["AuthorizationFailed", "Data sinks can't be reused"]
    ))
  }

  timeouts {
    create = "10m"
    update = "10m"
  }
}

# 削除のときは、送る設定を消す。
resource "azapi_resource_action" "activity_log_off" {
  type        = "Microsoft.Insights/diagnosticSettings@2021-05-01-preview"
  resource_id = local.activity_log_setting_id
  method      = "DELETE"
  when        = "destroy"
}
