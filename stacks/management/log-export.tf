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

  # 作ったばかりのワークスペースでは、Azure が「テーブルへの権限が足りない」（400 InvalidParameter）と
  # 断ることがある。書き出しのルールは、書き出すテーブルの全部を読める権限を求める（https://aka.ms/larbac）。
  # その確認が、作ったばかりのワークスペースに追い付くまで、少し時間がかかる（2026-12-25 に実環境で、
  # ワークスペースを作って 24 秒後の要求が断られた。43 秒後だった回と、8 分後に試した要求は通った。
  # パイプラインの ID は、サブスクリプションの所有者で、権限は足りている）。待ってやり直す。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["insufficient permissions on table"])
  }

  # テーブルの長期保管の設定を先に済ませる（書き出すテーブルが、ワークスペースにあることを確かめる）。
  depends_on = [azapi_update_resource.long_term_table]
}
