# 監査のログの、不変ストレージへの書き出し（切り替え項目 log_immutable_export。ADR-0042）。
#
# 書き出すのは、長期保管するテーブル（config/logging.yaml の long_term_retention）。
# 書き出し先は、基盤を削除しても残す log-archive スタックが、このスタックより先に作っている。
# テーブルごとのコンテナー（am-<テーブル名>）と、その保持の設定も、log-archive スタックが用意する。
#
# ルールはワークスペースの一部なので、基盤を削除すると、ワークスペースと一緒に消える。

resource "azapi_resource" "log_export" {
  count = local.toggles.log_immutable_export ? 1 : 0

  type      = "Microsoft.OperationalInsights/workspaces/dataExports@2026-03-01"
  parent_id = azapi_resource.workspace.id
  name      = "to-log-archive"

  body = {
    properties = {
      destination = { resourceId = local.resources.log_archive_storage_account_id }
      tableNames  = keys(local.logging.long_term_retention)
      enable      = true
    }
  }

  response_export_values = []

  # テーブルの長期保管の設定を先に済ませる（書き出すテーブルが、ワークスペースにあることを確かめる）。
  depends_on = [azapi_update_resource.long_term_table]
}
